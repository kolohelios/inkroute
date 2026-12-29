/* Native supervisor for the trusted inkroute-revcity launcher (macOS only). */
#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <limits.h>
#include <signal.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/proc.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef RSS_LIMIT_BYTES
#define RSS_LIMIT_BYTES (1280ULL * 1024 * 1024)
#endif
#ifndef WALL_MS
#define WALL_MS 90000ULL
#endif

#define MODEL "revcity_july_2025.mlmodel"
#define SANDBOX "/usr/bin/sandbox-exec"

enum { FAILURE = 1, UNAVAILABLE = 3, RSS_EXCEEDED = 5, MODEL_MAX_BYTES = 16156526 };
enum parent_state { PARENT_ALIVE, PARENT_LOST, PARENT_ERROR };
extern char **environ;

static pid_t host_pid(void)
{
    const char *s = getenv("INKROUTE_HOST_PID");
    int pid = 0;
    for (; s && *s; ++s) {
        int digit = *s - '0';
        if (digit < 0 || digit > 9 || pid > (INT_MAX - digit) / 10)
            return 0;
        pid = pid * 10 + digit;
    }
    return pid;
}

static enum parent_state process_status(pid_t pid, pid_t expected_parent)
{
    struct proc_bsdinfo info;
    int n = proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, sizeof(info));
    if (n != (int)sizeof(info) || info.pbi_pid != (unsigned)pid)
        return PARENT_ERROR;
    if (info.pbi_status == SZOMB ||
        (expected_parent && info.pbi_ppid != (unsigned)expected_parent))
        return PARENT_LOST;
    return PARENT_ALIVE;
}

static enum parent_state parent_chain_status(pid_t parent, pid_t host)
{
    if (getppid() != parent)
        return PARENT_LOST;
    // The inner must detect host loss even when the outer is suspended.
    // Check host liveness and confirm the outer still has that parent.
    enum parent_state host_state = host ? process_status(host, 0) : PARENT_ALIVE;
    enum parent_state state = process_status(parent, host);
    if (getppid() != parent)
        return PARENT_LOST;
    return state == PARENT_ALIVE ? host_state : state;
}

static enum parent_state parent_status(pid_t parent)
{
    return parent_chain_status(parent, 0);
}

static bool private_cwd(int fd, const char *path)
{
    struct stat dir, named;
    return fstat(fd, &dir) == 0 && S_ISDIR(dir.st_mode) &&
           dir.st_uid == geteuid() && (dir.st_mode & 07777) == 0700 &&
           lstat(path, &named) == 0 && dir.st_dev == named.st_dev &&
           dir.st_ino == named.st_ino;
}

static bool now_ms(uint64_t *ms)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
        return false;
    *ms = (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
    return true;
}

static bool within_wall(uint64_t start)
{
    uint64_t now;
    return now_ms(&now) && now - start < WALL_MS;
}

static bool stage_model(int src, int dst, off_t size, pid_t outer, pid_t host, uint64_t start)
{
    char buf[65536];
    off_t copied = 0;
    while (parent_chain_status(outer, host) == PARENT_ALIVE && within_wall(start)) {
        ssize_t n = read(src, buf, sizeof(buf));
        if (n < 0 && errno == EINTR)
            continue;
        if (n == 0)
            return copied == size && fchmod(dst, 0400) == 0;
        if (n < 0 || n > size - copied)
            return false;
        for (ssize_t offset = 0; offset < n;) {
            ssize_t written = write(dst, buf + offset, (size_t)(n - offset));
            if (written < 0 && errno == EINTR)
                continue;
            if (written <= 0)
                return false;
            offset += written;
        }
        copied += n;
    }
    return false;
}

static pid_t reap(pid_t child, int *status, int options, struct rusage *usage)
{
    pid_t result;
    do {
        result = wait4(child, status, options, usage);
    } while (result < 0 && errno == EINTR);
    return result;
}

static int worker_status(pid_t result, pid_t child, const int *status,
                         const struct rusage *usage)
{
    if (result != child || usage->ru_maxrss <= 0)
        return FAILURE;
    // Darwin reports the reaped direct child's peak RSS in bytes.
    if ((uint64_t)usage->ru_maxrss >= RSS_LIMIT_BYTES)
        return RSS_EXCEEDED;
    // Exit 5 is reserved for an RSS limit observed by the guard.
    if (!WIFEXITED(*status) || WEXITSTATUS(*status) == RSS_EXCEEDED)
        return FAILURE;
    return WEXITSTATUS(*status);
}

static int supervise(pid_t child, pid_t outer, pid_t host, uint64_t start)
{
    int status, rc = FAILURE;
    struct rusage usage = {0};
    unsigned missing = 0;
    while (parent_chain_status(outer, host) == PARENT_ALIVE && within_wall(start)) {
        pid_t result = reap(child, &status, WNOHANG, &usage);
        if (result != 0)
            return worker_status(result, child, &status, &usage);

        struct proc_taskallinfo info;
        int n = proc_pidinfo(child, PROC_PIDTASKALLINFO, 0, &info, sizeof(info));
        if (n != (int)sizeof(info) || info.pbsd.pbi_status == SZOMB) {
            // Darwin can withdraw task info before wait4 sees an exiting
            // process. Allow up to five ticks for a sample or reaping. A
            // successful exit still requires the kernel's peak RSS record.
            if (++missing > 5)
                break;
            (void)nanosleep(&(struct timespec){.tv_nsec = 20000000}, NULL);
            continue;
        }
        missing = 0;
        if (info.pbsd.pbi_pid != (unsigned)child ||
            info.pbsd.pbi_ppid != (unsigned)getpid())
            break;
        if (info.ptinfo.pti_resident_size >= RSS_LIMIT_BYTES) {
            rc = RSS_EXCEEDED;
            break;
        }
        (void)nanosleep(&(struct timespec){.tv_nsec = 20000000}, NULL);
    }

    // Keep ownership of the PID until after any signal. Only this child is targeted.
    if (reap(child, &status, WNOHANG, NULL) == 0) {
        (void)kill(child, SIGKILL);
        (void)reap(child, &status, 0, NULL);
    }
    return rc;
}

static bool sandbox_args(int argc, char **argv)
{
    if (argc < 6 || argv[1][0] != '/' || strcmp(argv[2], SANDBOX) != 0 ||
        strcmp(argv[3], "-p") != 0 || !argv[4][0])
        return false;
    // Only the launcher's inline profile and parameter form, never -f or -n.
    int i = 5;
    while (i + 1 < argc && strcmp(argv[i], "-D") == 0)
        i += 2;
    return i < argc && argv[i][0] == '/';
}

static int spawn_worker(pid_t *child, char **args)
{
    posix_spawnattr_t attr;
    posix_spawn_file_actions_t actions;
    if (posix_spawnattr_init(&attr) != 0)
        return FAILURE;
    if (posix_spawn_file_actions_init(&actions) != 0) {
        (void)posix_spawnattr_destroy(&attr);
        return FAILURE;
    }
    // Forward only stdio, with the original environment and process group.
    int error = posix_spawnattr_setflags(&attr, POSIX_SPAWN_CLOEXEC_DEFAULT);
    for (int fd = STDIN_FILENO; !error && fd <= STDERR_FILENO; ++fd)
        error = posix_spawn_file_actions_addinherit_np(&actions, fd);
    int rc = FAILURE;
    if (!error) {
        error = posix_spawn(child, SANDBOX, &actions, &attr, args, environ);
        rc = !error ? 0 : (error == EAGAIN || error == ENOMEM ? FAILURE : UNAVAILABLE);
    }
    (void)posix_spawn_file_actions_destroy(&actions);
    (void)posix_spawnattr_destroy(&attr);
    return rc;
}

static void close_stdio(void)
{
    for (int fd = STDIN_FILENO; fd <= STDERR_FILENO; ++fd)
        (void)close(fd);
}

static int run_inner(char **argv, pid_t outer, pid_t host, uint64_t start)
{
    const char *scratch = getenv("INKROUTE_SCRATCH");
    char cwd[PATH_MAX];
    if (!scratch || !getcwd(cwd, sizeof(cwd)) || strcmp(cwd, scratch) != 0 ||
        strcmp(cwd, "/") == 0)
        return UNAVAILABLE;
    int dir = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0 || !private_cwd(dir, cwd))
        return UNAVAILABLE;

    enum parent_state initial = parent_chain_status(outer, host);
    int rc = initial == PARENT_LOST ? UNAVAILABLE : FAILURE;
    bool staged = false;
    if (initial != PARENT_ALIVE)
        goto cleanup;

    rc = UNAVAILABLE;
    // Keep this descriptor (and the inode lock) until process exit, not in the child.
    int src = open(argv[1], O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat model;
    if (src < 0 || fstat(src, &model) != 0 || !S_ISREG(model.st_mode) ||
        flock(src, LOCK_EX | LOCK_NB) != 0 || fstat(src, &model) != 0 ||
        model.st_size < 1 || model.st_size > MODEL_MAX_BYTES)
        goto cleanup;
    rc = FAILURE;
    if (parent_chain_status(outer, host) != PARENT_ALIVE || !within_wall(start))
        goto cleanup;
    int dst = openat(dir, MODEL, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0400);
    if (dst < 0) {
        if (errno == EEXIST)
            rc = UNAVAILABLE;
        goto cleanup;
    }
    staged = true;
    bool copied = stage_model(src, dst, model.st_size, outer, host, start);
    if (close(dst) != 0 || !copied ||
        parent_chain_status(outer, host) != PARENT_ALIVE || !within_wall(start))
        goto cleanup;

    pid_t child;
    rc = spawn_worker(&child, argv + 2);
    if (rc != 0)
        goto cleanup;
    // The sandboxed worker alone owns the protocol pipes after spawn.
    close_stdio();
    rc = supervise(child, outer, host, start);

cleanup:
    if (staged && unlinkat(dir, MODEL, 0) != 0)
        rc = FAILURE;
    enum parent_state state = parent_chain_status(outer, host);
    switch (state) {
    case PARENT_LOST:
    case PARENT_ERROR:
        // Lookup can fail before reparenting is visible. rmdir never removes contents.
        if (private_cwd(dir, cwd))
            (void)rmdir(cwd);
        if (state == PARENT_ERROR || rc == 0)
            rc = FAILURE;
        break;
    case PARENT_ALIVE:
        if (rc == 0 && !within_wall(start))
            rc = FAILURE;
        break;
    }
    return rc;
}

static int wait_inner(pid_t inner, pid_t host)
{
    // Only the inner enforces the wall limit. While the host lives, wait
    // for cleanup and preserve the inner's exit status, including RSS 5.
    while (parent_status(host) == PARENT_ALIVE) {
        int status;
        pid_t result = reap(inner, &status, WNOHANG, NULL);
        if (result != 0)
            return result == inner && WIFEXITED(status) ? WEXITSTATUS(status) : FAILURE;
        (void)nanosleep(&(struct timespec){.tv_nsec = 20000000}, NULL);
    }
    // Exit without signaling or blocking: the inner detects parent loss.
    return FAILURE;
}

int main(int argc, char **argv)
{
    uint64_t start;
    if (!now_ms(&start))
        return FAILURE;
    pid_t host = host_pid();
    if (host <= 1 || !sandbox_args(argc, argv))
        return UNAVAILABLE;
    for (int fd = STDIN_FILENO; fd <= STDERR_FILENO; ++fd) {
        if (fcntl(fd, F_GETFD) < 0)
            return UNAVAILABLE;
    }

    // Both native levels need waitable children even if SIGCHLD was ignored.
    struct sigaction action = {.sa_handler = SIG_DFL};
    if (sigemptyset(&action.sa_mask) != 0 || sigaction(SIGCHLD, &action, NULL) != 0)
        return FAILURE;
    pid_t outer = getpid();
    enum parent_state initial = parent_status(host);
    if (initial != PARENT_ALIVE)
        return initial == PARENT_LOST ? UNAVAILABLE : FAILURE;
    pid_t inner = fork();
    if (inner < 0)
        return FAILURE;
    if (inner == 0)
        _exit(run_inner(argv, outer, host, start));

    close_stdio();
    return wait_inner(inner, host);
}
