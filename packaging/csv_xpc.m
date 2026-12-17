// A fresh signed broker and a fresh application-scoped service for each request.
// XPC transports only the two pipe endpoints, never a file URL or a command.
#import <Foundation/Foundation.h>
#import <Security/SecTask.h>
#import <xpc/xpc.h>
#import <dlfcn.h>
#import <fcntl.h>
#import <mach/mach.h>
#import <sys/resource.h>
#import <sys/stat.h>
#import <unistd.h>

#define BROKER "io.github.leslieeeth.incake.CSVBroker"
#define READER BROKER ".Reader"

static bool pipe_end(int fd, int mode) {
    struct stat info;
    int flags = fcntl(fd, F_GETFL);
    return flags >= 0 && (flags & O_ACCMODE) == mode &&
           fstat(fd, &info) == 0 && S_ISFIFO(info.st_mode);
}

#ifdef INCAKE_READER
__attribute__((visibility("default"))) int incake_reader_isolated(void) {
    SecTaskRef task = SecTaskCreateFromSelf(NULL);
    if (!task) return false;
    CFTypeRef sandbox = SecTaskCopyValueForEntitlement(task, CFSTR("com.apple.security.app-sandbox"), NULL);
    CFRelease(task);
    bool ok = sandbox && CFEqual(sandbox, kCFBooleanTrue);
    if (sandbox) CFRelease(sandbox);
    return ok;
}

static dispatch_source_t watchdog;
static void limits(void) {
    struct rlimit core = {0, 0}, cpu = {6, 7};
    if (setrlimit(RLIMIT_CORE, &core) || setrlimit(RLIMIT_CPU, &cpu)) _exit(70);
    alarm(10);
    watchdog = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0,
                                       dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0));
    if (!watchdog) _exit(70);
    dispatch_source_set_timer(watchdog, DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC, 0);
    dispatch_source_set_event_handler(watchdog, ^{
        mach_task_basic_info_data_t info;
        mach_msg_type_number_t size = MACH_TASK_BASIC_INFO_COUNT;
        if (task_info(mach_task_self(), MACH_TASK_BASIC_INFO, (task_info_t)&info, &size) != KERN_SUCCESS ||
            info.resident_size > 256ULL * 1024 * 1024) _exit(70);
    });
    dispatch_resume(watchdog);
}

static int parse(xpc_object_t request) {
    int input = xpc_dictionary_dup_fd(request, "in");
    int output = xpc_dictionary_dup_fd(request, "out");
    if (input < 3 || output < 3 || !pipe_end(input, O_RDONLY) || !pipe_end(output, O_WRONLY) ||
        dup2(input, STDIN_FILENO) < 0 || dup2(output, STDOUT_FILENO) < 0) return 70;
    close(input);
    close(output);
    // Reader.xpc -> XPCServices -> Contents -> CSVBroker.app -> Helpers -> Contents.
    NSURL *base = NSBundle.mainBundle.bundleURL;
    for (int i = 0; i < 5; ++i) base = base.URLByDeletingLastPathComponent;
    NSURL *resources = [base URLByAppendingPathComponent:@"Resources"];
    NSURL *runtime = [resources URLByAppendingPathComponent:@"runtime"];
    NSURL *python = [runtime URLByAppendingPathComponent:@"bin/python3.12"];
    NSURL *lib = [runtime URLByAppendingPathComponent:@"lib/libpython3.12.dylib"];
    NSURL *root = [resources URLByAppendingPathComponent:@"app"];
    void *handle = dlopen(lib.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
    if (!handle) return 71;
    int (*entry)(int, char **) = dlsym(handle, "Py_BytesMain");
    void (*sethome)(const wchar_t *) = dlsym(handle, "Py_SetPythonHome");
    wchar_t *(*decode)(const char *, size_t *) = dlsym(handle, "Py_DecodeLocale");
    if (!entry || !decode || !sethome) return 72;
    wchar_t *home = decode(runtime.fileSystemRepresentation, NULL);
    if (!home) return 73;
    sethome(home);
    char *argv[] = {(char *)python.fileSystemRepresentation, "-ISB", "-X", "pycache_prefix=/dev/null",
        "-c", "import sys;sys.path.insert(0,sys.argv[1]);from core.adapters import csv_worker;csv_worker.main()",
        (char *)root.fileSystemRepresentation, NULL};
    return entry(7, argv);
}

static void accept_broker(xpc_connection_t peer) {
    if (xpc_connection_set_peer_code_signing_requirement(peer, "identifier \"" BROKER "\"")) _exit(70);
    __block int state = 0;
    xpc_connection_set_event_handler(peer, ^(xpc_object_t event) {
        if (xpc_get_type(event) != XPC_TYPE_DICTIONARY) _exit(0);
        xpc_object_t response = xpc_dictionary_create_reply(event);
        if (!response || !incake_reader_isolated()) _exit(70);
        if (state == 0 && xpc_dictionary_get_uint64(event, "hello") == 1) {
            state = 1;
            xpc_dictionary_set_uint64(response, "ready", 1);
        } else if (state == 1 && xpc_dictionary_get_count(event) == 2) {
            state = 2;
            limits();
            int rc = parse(event);
            xpc_dictionary_set_int64(response, "status", rc);
        } else {
            _exit(70);
        }
        // Remain alive while the broker verifies the sender's code signature.
        xpc_connection_send_message(peer, response);
    });
}

int main(void) {
    xpc_main(accept_broker);
}
#else
static xpc_object_t exchange(xpc_connection_t peer, xpc_object_t request) {
    xpc_object_t r = xpc_connection_send_message_with_reply_sync(peer, request);
    if (xpc_get_type(r) != XPC_TYPE_DICTIONARY) {
        fprintf(stderr, "CSV service connection unavailable\n");
        exit(70);
    }
    return r;
}

int main(void) {
    alarm(11);
    if (!pipe_end(STDIN_FILENO, O_RDONLY) || !pipe_end(STDOUT_FILENO, O_WRONLY)) return 70;
    xpc_connection_t peer = xpc_connection_create(READER, NULL);
    if (!peer || xpc_connection_set_peer_code_signing_requirement(peer, READER_REQUIREMENT)) return 70;
    xpc_connection_set_event_handler(peer, ^(xpc_object_t event) {});
    xpc_connection_resume(peer);
    xpc_object_t hello = xpc_dictionary_create_empty();
    xpc_dictionary_set_uint64(hello, "hello", 1);
    if (xpc_dictionary_get_uint64(exchange(peer, hello), "ready") != 1) return 70;
    xpc_object_t data = xpc_dictionary_create_empty();
    xpc_dictionary_set_fd(data, "in", STDIN_FILENO);
    xpc_dictionary_set_fd(data, "out", STDOUT_FILENO);
    xpc_object_t r = exchange(peer, data);
    xpc_object_t status = xpc_dictionary_get_value(r, "status");
    if (!status || xpc_get_type(status) != XPC_TYPE_INT64) return 70;
    return (int)xpc_int64_get_value(status);
}
#endif
