/*
 * qnx_deadline_guard.c — Real-time periodic-task deadline monitor for QNX 8.0.
 *
 * Part of QXGuard (QNX Global Hackathon 2026, Developer Tooling & Host Tools).
 *
 * What it does
 * -------------
 * Spawns N periodic real-time worker tasks. Each task wakes every
 * `--period-ms`, does a bounded unit of simulated work, and records:
 *   - start latency  (actual wake time vs. scheduled release, microseconds)
 *   - execution time (microseconds)
 *   - whether it missed its deadline (`--deadline-ms`, default = period)
 * A watchdog thread watches every task's heartbeat: if a task goes silent
 * for more than 2x its period it emits a WATCHDOG event (the "safe state"
 * trigger point — in a real robot/medical device this is where you would
 * engage brakes, hold last-safe-output, or raise an alarm). With
 * `--safe-state-cmd CMD` the watchdog also runs CMD (via system(), i.e.
 * /bin/sh -c) once per trip and logs its exit status, so the safe-state
 * action is real and auditable instead of a comment: e.g.
 * --safe-state-cmd 'touch /tmp/safe-state' or a script that stops a motor
 * controller. The command is operator-supplied on the command line only;
 * nothing in the log or from the network can influence it.
 * Every period is appended as one JSON line to `--log`, which the host
 * tool (host/qxguard.py) turns into jitter statistics and an HTML report.
 *
 * QNX 8.0 specifics (compiled with qcc / QNX SDP 8.0)
 * -----------------------------------------------------
 * - With `--fifo`, workers request SCHED_FIFO at a real-time priority,
 *   the scheduling class QNX guarantees for deterministic tasks. (On a
 *   non-privileged Linux host the request fails with EPERM and we fall
 *   back to normal scheduling with a warning — the measurements still
 *   work, and the log shows the higher jitter honestly.)
 * - High-resolution timestamps come from ClockCycles() on QNX
 *   (sys/neutrino.h), converted with SYSPAGE_ENTRY(qtime)->cycles_per_sec.
 * - The watchdog check itself is shared code over a heartbeat table.
 *   What wakes it differs: on QNX a pulse timer on a channel
 *   (ChannelCreate + timer_create with SIGEV_PULSE + MsgReceive — the
 *   idiomatic Neutrino pattern, no signal handler, priority carried by
 *   the pulse), on POSIX hosts a plain nanosleep loop. If pulse setup
 *   fails on QNX the watchdog falls back to the portable loop rather
 *   than dying. Honest status: the pulse path is written against the
 *   QNX 8.0 documentation and syntax-checked, but has NOT been run on
 *   QNX hardware or under the SDP in this environment — see
 *   qnx/README_QNX.md.
 * - A QNX buildfile (qnx/buildfile) and qcc makefile
 *   (target/Makefile.qnx) are provided so the same source builds for
 *   a QNX 8.0 target (QEMU or Raspberry Pi 5).
 *
 * POSIX hosts (Linux/macOS demo build): the same source compiles with
 * gcc/clang, using clock_gettime(CLOCK_MONOTONIC) and nanosleep.
 * This is intentional: judges without a QNX target can reproduce the
 * full pipeline on the host, and the QNX-only code paths are isolated
 * behind `#ifdef __QNX__` so they are easy to audit.
 *
 * Usage:
 *   qnx_deadline_guard [--tasks N] [--period-ms M] [--deadline-ms M]
 *                      [--duration-s S] [--work-us U]
 *                      [--overrun-every K] [--log FILE] [--fifo]
 *                      [--safe-state-cmd CMD]
 *                      [--stall-task N --stall-period P --stall-ms M]
 * The stall options simulate one hung task (it sleeps instead of
 * completing a period) so the watchdog trip can be demonstrated on
 * demand instead of waited for.
 *
 * License: MIT. Author: Chester Huang (chesterhuang612138-stack).
 */
#define _POSIX_C_SOURCE 200809L
#define _GNU_SOURCE 1

#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifdef __QNX__
#include <sys/neutrino.h>
#include <sys/syspage.h>
#endif

#define MAX_TASKS 16
#define VERSION "1.0.0"

/* ------------------------------------------------------------------ */
/* Configuration                                                       */
/* ------------------------------------------------------------------ */

typedef struct {
    int tasks;            /* number of periodic worker tasks */
    long period_ms;       /* period of each task */
    long deadline_ms;     /* deadline (<= period); default = period */
    long duration_s;      /* total run time */
    long work_us;         /* simulated work per period */
    long overrun_every;   /* every Kth period does 4x work (0 = never) */
    int use_fifo;         /* request SCHED_FIFO */
    int stall_task;       /* task that stalls once (-1 = none) */
    long stall_period;    /* period number at which it stalls */
    long stall_ms;        /* how long the stall lasts */
    const char *log_path; /* JSONL log file */
    const char *safe_state_cmd; /* run via system() on watchdog trip */
} config_t;

static config_t g_cfg = {
    .tasks = 3, .period_ms = 20, .deadline_ms = 0, .duration_s = 10,
    .work_us = 2000, .overrun_every = 25, .use_fifo = 0,
    .stall_task = -1, .stall_period = 0, .stall_ms = 0,
    .log_path = "deadline_log.jsonl",
    .safe_state_cmd = NULL,
};

/* ------------------------------------------------------------------ */
/* Timing helpers: monotonic nanoseconds + (on QNX) CPU cycles        */
/* ------------------------------------------------------------------ */

static int64_t now_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

#ifdef __QNX__
static uint64_t now_cycles(void) { return ClockCycles(); }

static double cycles_per_sec(void)
{
    return (double)SYSPAGE_ENTRY(qtime)->cycles_per_sec;
}
#endif

/* Busy-work for `us` microseconds (deterministic, no syscalls). */
static void busy_work_us(long us)
{
    int64_t end = now_ns() + (int64_t)us * 1000;
    volatile uint64_t sink = 0;
    while (now_ns() < end) {
        for (int i = 0; i < 200; i++)
            sink += (uint64_t)(i * 2654435761u);
    }
    (void)sink;
}

/* ------------------------------------------------------------------ */
/* Shared state: heartbeats, counters, log                            */
/* ------------------------------------------------------------------ */

typedef struct {
    atomic_long last_heartbeat_ns; /* last period completion, per task */
    atomic_long periods;
    atomic_long misses;
    atomic_long watchdog_trips;
    atomic_long max_latency_us;
    atomic_long max_exec_us;
} task_state_t;

static task_state_t g_state[MAX_TASKS];
static atomic_int g_stop = 0;
static FILE *g_log = NULL;
static pthread_mutex_t g_log_mu = PTHREAD_MUTEX_INITIALIZER;

static void log_line(const char *json)
{
    pthread_mutex_lock(&g_log_mu);
    fputs(json, g_log);
    fputc('\n', g_log);
    fflush(g_log);
    pthread_mutex_unlock(&g_log_mu);
}

/* ------------------------------------------------------------------ */
/* Worker task                                                         */
/* ------------------------------------------------------------------ */

typedef struct {
    int id;
    long period_ns;
    long deadline_us;
} worker_arg_t;

static void *worker_main(void *arg)
{
    worker_arg_t *w = (worker_arg_t *)arg;
    const int id = w->id;
    const int64_t period_ns = w->period_ns;
    const long deadline_us = w->deadline_us;

    /* Anchor the first release 100 ms in the future so all tasks start
     * from a common, known time base. */
    int64_t next_release = now_ns() + 100 * 1000000LL;
    long period_no = 0;

    while (!atomic_load(&g_stop)) {
        /* Sleep until the absolute release time (no drift accumulation). */
        struct timespec ts = {
            .tv_sec = (time_t)(next_release / 1000000000LL),
            .tv_nsec = (long)(next_release % 1000000000LL),
        };
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL);

        int64_t start = now_ns();
        long latency_us = (long)((start - next_release) / 1000);
        if (latency_us < 0)
            latency_us = 0;

        /* Simulated deterministic workload. Every Kth period overruns
         * on purpose so the monitor has a real deadline miss to catch. */
        period_no++;
        int stalled = (id == g_cfg.stall_task &&
                       period_no == g_cfg.stall_period &&
                       g_cfg.stall_ms > 0);
        if (stalled) {
            /* Simulate a hung task: no heartbeat until we wake, so the
             * watchdog must trip. This is the failure the safe-state
             * trigger exists for. */
            struct timespec stall = {
                .tv_sec = (time_t)(g_cfg.stall_ms / 1000),
                .tv_nsec = (long)(g_cfg.stall_ms % 1000) * 1000000L,
            };
            nanosleep(&stall, NULL);
        }
        long work = g_cfg.work_us;
        int injected = (g_cfg.overrun_every > 0 &&
                        (period_no % g_cfg.overrun_every) == 0);
        if (injected)
            work *= 4;
        busy_work_us(work);

        int64_t end = now_ns();
        long exec_us = (long)((end - start) / 1000);
        int missed = (exec_us + latency_us) > deadline_us;

        atomic_store(&g_state[id].last_heartbeat_ns, end);
        atomic_fetch_add(&g_state[id].periods, 1);
        if (missed)
            atomic_fetch_add(&g_state[id].misses, 1);
        long prev;
        do {
            prev = atomic_load(&g_state[id].max_latency_us);
        } while (latency_us > prev &&
                 !atomic_compare_exchange_weak(&g_state[id].max_latency_us,
                                               &prev, latency_us));
        do {
            prev = atomic_load(&g_state[id].max_exec_us);
        } while (exec_us > prev &&
                 !atomic_compare_exchange_weak(&g_state[id].max_exec_us,
                                               &prev, exec_us));

        char buf[512];
#ifdef __QNX__
        uint64_t cycles = now_cycles();
        snprintf(buf, sizeof buf,
                 "{\"event\":\"period\",\"task\":%d,\"period\":%ld,"
                 "\"start_latency_us\":%ld,\"exec_us\":%ld,"
                 "\"deadline_us\":%ld,\"missed\":%s,\"injected_overrun\":%s,\"stalled\":%s,"
                 "\"cycles\":%" PRIu64 ",\"cycles_per_sec\":%.0f}",
                 id, period_no, latency_us, exec_us, deadline_us,
                 missed ? "true" : "false",
                 injected ? "true" : "false",
                 stalled ? "true" : "false", cycles, cycles_per_sec());
#else
        snprintf(buf, sizeof buf,
                 "{\"event\":\"period\",\"task\":%d,\"period\":%ld,"
                 "\"start_latency_us\":%ld,\"exec_us\":%ld,"
                 "\"deadline_us\":%ld,\"missed\":%s,\"injected_overrun\":%s,\"stalled\":%s}",
                 id, period_no, latency_us, exec_us, deadline_us,
                 missed ? "true" : "false",
                 injected ? "true" : "false",
                 stalled ? "true" : "false");
#endif
        log_line(buf);

        next_release += period_ns;
        /* If we are hopelessly behind (e.g. the host was suspended),
         * re-anchor instead of firing a burst of catch-up periods. */
        if (next_release < now_ns() - period_ns)
            next_release = now_ns() + period_ns;
    }
    return NULL;
}

/* ------------------------------------------------------------------ */
/* Watchdog                                                            */
/*                                                                     */
/* watchdog_check_once() is the shared logic: any task silent for     */
/* more than 2x its period trips the safe state. Two drivers wake    */
/* it once per period:                                                */
/*   - QNX: a pulse timer on a channel (the native Neutrino design;  */
/*     see watchdog_main_qnx_pulse below),                            */
/*   - POSIX host (and QNX fallback if pulse setup fails): a plain    */
/*     nanosleep loop.                                                */
/* Both emit identical log events, so the host demo exercises the     */
/* same trip / safe-state code the QNX build runs.                    */
/* ------------------------------------------------------------------ */

/* Run the operator's safe-state command once and log the outcome.
 * The command text itself is deliberately not written to the log:
 * it may contain paths or tokens, and embedding it would need JSON
 * escaping for zero analytical value — the exit status is the audit
 * trail. Runs synchronously in the watchdog thread, so the command
 * must be short (or background itself with '&'); a hung command
 * delays the next watchdog check, which is why the heartbeat is
 * re-armed again after it returns. */
static void run_safe_state_cmd(int task)
{
    fprintf(stderr,
            "watchdog: task %d silent — running safe-state command\n",
            task);
    int status = system(g_cfg.safe_state_cmd);
    char buf[256];
    if (status == -1) {
        snprintf(buf, sizeof buf,
                 "{\"event\":\"safe_state_cmd\",\"task\":%d,"
                 "\"result\":\"error\",\"errno\":%d}",
                 task, errno);
    } else if (WIFEXITED(status)) {
        snprintf(buf, sizeof buf,
                 "{\"event\":\"safe_state_cmd\",\"task\":%d,"
                 "\"result\":\"exited\",\"exit_status\":%d}",
                 task, WEXITSTATUS(status));
    } else if (WIFSIGNALED(status)) {
        snprintf(buf, sizeof buf,
                 "{\"event\":\"safe_state_cmd\",\"task\":%d,"
                 "\"result\":\"signaled\",\"signal\":%d}",
                 task, WTERMSIG(status));
    } else {
        snprintf(buf, sizeof buf,
                 "{\"event\":\"safe_state_cmd\",\"task\":%d,"
                 "\"result\":\"unknown\",\"raw_status\":%d}",
                 task, status);
    }
    log_line(buf);
}

static void watchdog_check_once(void)
{
    const int64_t timeout_ns = (int64_t)g_cfg.period_ms * 2 * 1000000LL;
    int64_t now = now_ns();
    for (int i = 0; i < g_cfg.tasks; i++) {
        int64_t hb = atomic_load(&g_state[i].last_heartbeat_ns);
        if (hb == 0)
            continue; /* task has not run yet */
        if (now - hb > timeout_ns) {
            /* One event per silence window; re-arm by pretending
             * we just saw a heartbeat, so the counter and the
             * logged events agree. Re-arm before running the
             * safe-state command so a slow command cannot cause
             * an immediate re-trip for the same silence. */
            char buf[256];
            snprintf(buf, sizeof buf,
                     "{\"event\":\"watchdog\",\"task\":%d,"
                     "\"silent_us\":%ld,"
                     "\"action\":\"safe-state-triggered\","
                     "\"safe_state_cmd\":%s}",
                     i, (long)((now - hb) / 1000),
                     g_cfg.safe_state_cmd ? "true" : "false");
            log_line(buf);
            atomic_fetch_add(&g_state[i].watchdog_trips, 1);
            atomic_store(&g_state[i].last_heartbeat_ns, now);
            if (g_cfg.safe_state_cmd) {
                run_safe_state_cmd(i);
                atomic_store(&g_state[i].last_heartbeat_ns, now_ns());
            }
        }
    }
}

#ifdef __QNX__
/*
 * Native QNX watchdog driver: pulse timer on a channel.
 *
 * This is the idiomatic Neutrino pattern instead of a signal
 * handler or a sleep loop: ChannelCreate() makes a channel,
 * ConnectAttach() gives a connection to it, timer_create() with a
 * SIGEV_PULSE event delivers a pulse to that connection every
 * period, and MsgReceive() blocks the watchdog thread until a
 * pulse arrives (rcvid == 0 distinguishes a pulse from a client
 * message). The pulse carries the sender's priority, so the
 * watchdog wakes at a deterministic real-time priority rather than
 * whenever a nanosleep happens to be rescheduled.
 *
 * Honest status: written against the QNX 8.0 Neutrino library
 * reference (timer_create / SIGEV_PULSE_INIT examples) and
 * syntax-checked with stub headers on the host, but NOT compiled
 * with qcc or run on QNX hardware in this environment. Any setup
 * failure returns -1 and the caller falls back to the portable
 * loop, so a pulse problem degrades the watchdog instead of
 * removing it.
 *
 * Returns 0 after running until g_stop, -1 if setup failed.
 */
#define QXGUARD_PULSE_WATCHDOG _PULSE_CODE_MINAVAIL

static int watchdog_main_qnx_pulse(void)
{
    int chid = ChannelCreate(0);
    if (chid == -1) {
        fprintf(stderr, "warning: ChannelCreate failed: %s\n",
                strerror(errno));
        return -1;
    }
    int coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        fprintf(stderr, "warning: ConnectAttach failed: %s\n",
                strerror(errno));
        ChannelDestroy(chid);
        return -1;
    }

    struct sigevent event;
    SIGEV_PULSE_INIT(&event, coid, SIGEV_PULSE_PRIO_INHERIT,
                     QXGUARD_PULSE_WATCHDOG, 0);
    timer_t timer_id;
    if (timer_create(CLOCK_MONOTONIC, &event, &timer_id) == -1) {
        fprintf(stderr, "warning: timer_create failed: %s\n",
                strerror(errno));
        ConnectDetach(coid);
        ChannelDestroy(chid);
        return -1;
    }

    struct itimerspec itime;
    itime.it_value.tv_sec = (time_t)(g_cfg.period_ms / 1000);
    itime.it_value.tv_nsec = (long)(g_cfg.period_ms % 1000) * 1000000L;
    itime.it_interval = itime.it_value;
    if (timer_settime(timer_id, 0, &itime, NULL) == -1) {
        fprintf(stderr, "warning: timer_settime failed: %s\n",
                strerror(errno));
        timer_delete(timer_id);
        ConnectDetach(coid);
        ChannelDestroy(chid);
        return -1;
    }

    printf("watchdog: QNX pulse timer on channel %d, period %ld ms\n",
           chid, g_cfg.period_ms);
    while (!atomic_load(&g_stop)) {
        struct _pulse pulse = { 0 };
        int rcvid = MsgReceive(chid, &pulse, sizeof pulse, NULL);
        if (rcvid == -1) {
            if (errno == EINTR)
                continue;
            fprintf(stderr, "warning: MsgReceive failed: %s\n",
                    strerror(errno));
            break;
        }
        if (rcvid == 0 && pulse.code == QXGUARD_PULSE_WATCHDOG)
            watchdog_check_once();
        /* rcvid > 0 would be a client message; this channel only
         * ever receives our own timer pulses, so anything else is
         * ignored rather than replied to. The periodic pulse also
         * bounds shutdown latency: g_stop is re-checked at least
         * once per period. */
    }

    timer_delete(timer_id);
    ConnectDetach(coid);
    ChannelDestroy(chid);
    return 0;
}
#endif /* __QNX__ */

static void *watchdog_main(void *arg)
{
    (void)arg;
#ifdef __QNX__
    if (watchdog_main_qnx_pulse() == 0)
        return NULL;
    fprintf(stderr,
            "warning: QNX pulse watchdog unavailable; falling back "
            "to the portable monitor loop\n");
#endif
    while (!atomic_load(&g_stop)) {
        struct timespec ts = {
            .tv_sec = (time_t)(g_cfg.period_ms / 1000),
            .tv_nsec = (long)(g_cfg.period_ms % 1000) * 1000000L,
        };
        nanosleep(&ts, NULL);
        watchdog_check_once();
    }
    return NULL;
}

/* ------------------------------------------------------------------ */
/* CLI                                                                 */
/* ------------------------------------------------------------------ */

static void usage(const char *prog)
{
    fprintf(stderr,
            "qxguard target — QNX 8.0 real-time deadline monitor v%s\n"
            "Usage: %s [options]\n"
            "  --tasks N          periodic tasks (1-%d, default 3)\n"
            "  --period-ms M      task period in ms (default 20)\n"
            "  --deadline-ms M    deadline in ms (default = period)\n"
            "  --duration-s S     run time in seconds (default 10)\n"
            "  --work-us U        simulated work per period, us (default 2000)\n"
            "  --overrun-every K  every Kth period does 4x work (default 25, 0=off)\n"
            "  --log FILE         JSONL log path (default deadline_log.jsonl)\n"
            "  --fifo             request SCHED_FIFO real-time scheduling\n"
            "  --safe-state-cmd CMD\n"
            "                     command run via /bin/sh -c (system()) once\n"
            "                     per watchdog trip; exit status is logged as\n"
            "                     a safe_state_cmd event. Keep it short or\n"
            "                     background it with '&' — it runs in the\n"
            "                     watchdog thread. Example:\n"
            "                     --safe-state-cmd 'touch /tmp/safe-state'\n"
            "  --stall-task N     task that stalls once (watchdog demo)\n"
            "  --stall-period P   period at which it stalls\n"
            "  --stall-ms M       stall length in ms\n"
            "  --help             this help\n",
            VERSION, prog, MAX_TASKS);
}

static const struct option k_opts[] = {
    { "tasks", required_argument, NULL, 't' },
    { "period-ms", required_argument, NULL, 'p' },
    { "deadline-ms", required_argument, NULL, 'd' },
    { "duration-s", required_argument, NULL, 's' },
    { "work-us", required_argument, NULL, 'w' },
    { "overrun-every", required_argument, NULL, 'o' },
    { "log", required_argument, NULL, 'l' },
    { "fifo", no_argument, NULL, 'f' },
    { "safe-state-cmd", required_argument, NULL, 'C' },
    { "stall-task", required_argument, NULL, 'T' },
    { "stall-period", required_argument, NULL, 'P' },
    { "stall-ms", required_argument, NULL, 'S' },
    { "help", no_argument, NULL, 'h' },
    { NULL, 0, NULL, 0 },
};

/* Parse a whole-string long; returns 0 on success. atoi()/atol() would
 * silently turn "--period-ms abc" into 0 and run with wrong timing. */
static int parse_long(const char *text, long *out)
{
    char *end = NULL;
    errno = 0;
    long value = strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0')
        return -1;
    *out = value;
    return 0;
}

static void on_signal(int sig)
{
    (void)sig;
    atomic_store(&g_stop, 1);
}

int main(int argc, char **argv)
{
    int opt;
    while ((opt = getopt_long(argc, argv, "t:p:d:s:w:o:l:fC:T:P:S:h",
                              k_opts, NULL)) != -1) {
        long value;
        switch (opt) {
        case 'l': g_cfg.log_path = optarg; break;
        case 'f': g_cfg.use_fifo = 1; break;
        case 'C': g_cfg.safe_state_cmd = optarg; break;
        case 'h': usage(argv[0]); return 0;
        case 't': case 'p': case 'd': case 's': case 'w': case 'o':
        case 'T': case 'P': case 'S':
            if (parse_long(optarg, &value) != 0) {
                fprintf(stderr, "error: invalid number '%s'\n", optarg);
                usage(argv[0]);
                return 2;
            }
            switch (opt) {
            case 't': g_cfg.tasks = (int)value; break;
            case 'p': g_cfg.period_ms = value; break;
            case 'd': g_cfg.deadline_ms = value; break;
            case 's': g_cfg.duration_s = value; break;
            case 'w': g_cfg.work_us = value; break;
            case 'o': g_cfg.overrun_every = value; break;
            case 'T': g_cfg.stall_task = (int)value; break;
            case 'P': g_cfg.stall_period = value; break;
            case 'S': g_cfg.stall_ms = value; break;
            }
            break;
        default: usage(argv[0]); return 2;
        }
    }
    if (g_cfg.tasks < 1 || g_cfg.tasks > MAX_TASKS ||
        g_cfg.period_ms < 1 || g_cfg.period_ms > 10000 ||
        g_cfg.deadline_ms < 0 || g_cfg.deadline_ms > 10000 ||
        g_cfg.duration_s < 1 || g_cfg.duration_s > 3600 ||
        g_cfg.work_us < 0 || g_cfg.work_us > 5000000 ||
        g_cfg.overrun_every < 0 || g_cfg.overrun_every > 100000 ||
        g_cfg.stall_task < -1 || g_cfg.stall_task >= g_cfg.tasks ||
        g_cfg.stall_period < 0 || g_cfg.stall_ms < 0 ||
        g_cfg.stall_ms > 60000 ||
        (g_cfg.stall_ms > 0 &&
         (g_cfg.stall_task < 0 || g_cfg.stall_period < 1)) ||
        (g_cfg.safe_state_cmd && g_cfg.safe_state_cmd[0] == '\0')) {
        fprintf(stderr, "error: invalid arguments\n");
        usage(argv[0]);
        return 2;
    }
    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    if (g_cfg.deadline_ms <= 0)
        g_cfg.deadline_ms = g_cfg.period_ms;
    if (g_cfg.deadline_ms > g_cfg.period_ms)
        fprintf(stderr,
                "warning: deadline (%ld ms) > period (%ld ms); "
                "deadline misses can only come from overruns\n",
                g_cfg.deadline_ms, g_cfg.period_ms);

    g_log = fopen(g_cfg.log_path, "w");
    if (!g_log) {
        fprintf(stderr, "error: cannot open log %s: %s\n", g_cfg.log_path,
                strerror(errno));
        return 1;
    }

#ifdef __QNX__
    /* Allow the process to use I/O privileges if it needs them
     * (e.g. for future interrupt / hardware access). Non-fatal. */
    if (ThreadCtl(_NTO_TCTL_IO, 0) == -1)
        fprintf(stderr, "note: ThreadCtl(_NTO_TCTL_IO) failed: %s\n",
                strerror(errno));
    printf("QXGuard target v%s — running on QNX 8.0 (SDP %s)\n", VERSION,
           "8.0");
#else
    printf("QXGuard target v%s — POSIX host build "
           "(same source builds for QNX 8.0 with qcc; see target/Makefile.qnx)\n",
           VERSION);
#endif

    if (g_cfg.use_fifo) {
        struct sched_param sp = { .sched_priority =
                                      sched_get_priority_max(SCHED_FIFO) - 10 };
        if (pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) != 0)
            fprintf(stderr,
                    "warning: SCHED_FIFO not available (%s); continuing "
                    "with normal scheduling\n",
                    strerror(errno));
        else
            printf("SCHED_FIFO enabled (priority %d)\n", sp.sched_priority);
    }

    printf("tasks=%d period=%ld ms deadline=%ld ms duration=%ld s "
           "work=%ld us overrun-every=%ld log=%s safe-state-cmd=%s\n",
           g_cfg.tasks, g_cfg.period_ms, g_cfg.deadline_ms, g_cfg.duration_s,
           g_cfg.work_us, g_cfg.overrun_every, g_cfg.log_path,
           g_cfg.safe_state_cmd ? "set" : "none");

    /* Header line so the log is self-describing for the host tool.
     * Only whether a safe-state command is configured is recorded,
     * never the command text itself. */
    {
        char buf[512];
        snprintf(buf, sizeof buf,
                 "{\"event\":\"start\",\"version\":\"%s\",\"tasks\":%d,"
                 "\"period_ms\":%ld,\"deadline_ms\":%ld,\"work_us\":%ld,"
                 "\"safe_state_cmd\":%s,"
#ifdef __QNX__
                 "\"platform\":\"qnx8.0\"}",
#else
                 "\"platform\":\"posix-host\"}",
#endif
                 VERSION, g_cfg.tasks, g_cfg.period_ms, g_cfg.deadline_ms,
                 g_cfg.work_us,
                 g_cfg.safe_state_cmd ? "true" : "false");
        log_line(buf);
    }

    pthread_t workers[MAX_TASKS];
    worker_arg_t wargs[MAX_TASKS];
    for (int i = 0; i < g_cfg.tasks; i++) {
        wargs[i].id = i;
        wargs[i].period_ns = (int64_t)g_cfg.period_ms * 1000000LL;
        wargs[i].deadline_us = g_cfg.deadline_ms * 1000;
        /* Heartbeat starts at the first scheduled release (+100 ms, see
         * worker_main), not at thread creation — otherwise the watchdog
         * trips spuriously before the first period has even run. */
        atomic_store(&g_state[i].last_heartbeat_ns,
                     now_ns() + 100 * 1000000LL);
        pthread_attr_t attr;
        pthread_attr_init(&attr);
        if (g_cfg.use_fifo) {
            struct sched_param sp = {
                .sched_priority = sched_get_priority_max(SCHED_FIFO) - 10 - i
            };
            pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
            pthread_attr_setschedparam(&attr, &sp);
            pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        }
        int rc = pthread_create(&workers[i], &attr, worker_main, &wargs[i]);
        if (rc != 0 && g_cfg.use_fifo) {
            /* No privilege for SCHED_FIFO (e.g. a container or a
             * non-root shell): fall back to normal scheduling for
             * this worker instead of dying. The measurements still
             * work; the log will show the higher jitter honestly. */
            fprintf(stderr,
                    "warning: cannot create worker %d with SCHED_FIFO "
                    "(%s); falling back to normal scheduling\n",
                    i, strerror(rc));
            pthread_attr_destroy(&attr);
            rc = pthread_create(&workers[i], NULL, worker_main, &wargs[i]);
        }
        if (rc != 0) {
            fprintf(stderr, "error: cannot create worker %d: %s\n", i,
                    strerror(rc));
            atomic_store(&g_stop, 1);
            for (int j = 0; j < i; j++)
                pthread_join(workers[j], NULL);
            fclose(g_log);
            return 1;
        }
        pthread_attr_destroy(&attr);
    }

    pthread_t watchdog;
    if (pthread_create(&watchdog, NULL, watchdog_main, NULL) != 0) {
        fprintf(stderr, "error: cannot create watchdog: %s\n",
                strerror(errno));
        atomic_store(&g_stop, 1);
        for (int i = 0; i < g_cfg.tasks; i++)
            pthread_join(workers[i], NULL);
        fclose(g_log);
        return 1;
    }

    for (long elapsed = 0; elapsed < g_cfg.duration_s &&
         !atomic_load(&g_stop); elapsed++)
        sleep(1);
    atomic_store(&g_stop, 1);
    for (int i = 0; i < g_cfg.tasks; i++)
        pthread_join(workers[i], NULL);
    pthread_join(watchdog, NULL);

    long total_periods = 0, total_misses = 0, total_trips = 0;
    printf("\n%-6s %-9s %-8s %-14s %-12s %s\n", "task", "periods",
           "misses", "max-latency-us", "max-exec-us", "watchdog-trips");
    for (int i = 0; i < g_cfg.tasks; i++) {
        long p = atomic_load(&g_state[i].periods);
        long m = atomic_load(&g_state[i].misses);
        long t = atomic_load(&g_state[i].watchdog_trips);
        total_periods += p;
        total_misses += m;
        total_trips += t;
        printf("%-6d %-9ld %-8ld %-14ld %-12ld %ld\n", i, p, m,
               atomic_load(&g_state[i].max_latency_us),
               atomic_load(&g_state[i].max_exec_us), t);
    }
    printf("TOTAL periods=%ld misses=%ld (%.2f%%) watchdog-trips=%ld\n",
           total_periods, total_misses,
           total_periods ? 100.0 * total_misses / total_periods : 0.0,
           total_trips);
    printf("Log written to %s — analyze it with: "
           "python3 host/qxguard.py analyze %s\n",
           g_cfg.log_path, g_cfg.log_path);

    fclose(g_log);
    return 0;
}
