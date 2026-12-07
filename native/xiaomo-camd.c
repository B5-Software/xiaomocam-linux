/*
 * xiaomo-camd.c — Pure Native Linux/Bionic Camera Daemon for XiaomoCamera (MT6737T)
 *
 * Directly drives /vendor/lib/hw/camera.mt6737t.so (HAL v1.0) +
 * /vendor/lib/hw/gralloc.mt6737t.so + OMX.MTK.VIDEO.ENCODER.AVC (HW H.264) +
 * AMediaMuxer (MP4) + libtinyalsa/AAC + 10-bit Pure Bayer RAW -> Adobe DNG 1.4.
 *
 * ZERO zygote, ZERO system_server, ZERO cameraserver, ZERO Java!
 *
 * Unix Socket: /data/debian/run/xiaomo-camd.sock (== /run/xiaomo-camd.sock in Debian)
 * Line Protocol (request -> single-line JSON response):
 *   status
 *   photo [raw=0|1]
 *   video_start [flat=0|1] [bitrate=20000000] [audio=0|1]
 *   video_stop
 *   preview
 *   set key=val [key2=val2 ...]
 *   sleep | wake | reopen | quit
 */

typedef unsigned char uint8_t;
typedef signed char int8_t;
typedef unsigned short uint16_t;
typedef short int16_t;
typedef int int32_t;
typedef unsigned int uint32_t;
typedef long long int64_t;
typedef unsigned long long uint64_t;
typedef unsigned int size_t;
typedef int ssize_t;
typedef uint32_t socklen_t;
typedef long time_t;
#define NULL ((void *)0)

/* --- Bionic libc / libdl declarations (freestanding -nostdinc) --- */
extern void __libc_init(void *raw_args, void (*onexit)(void),
                        int (*slingshot)(int, char**, char**), void *structors);
extern int printf(const char *fmt, ...);
extern int snprintf(char *str, size_t size, const char *fmt, ...);
extern int fflush(void *stream);
extern void *dlopen(const char *filename, int flag);
extern void *dlsym(void *handle, const char *symbol);
extern void *malloc(size_t size);
extern void free(void *ptr);
extern void *memset(void *s, int c, size_t n);
extern void *memcpy(void *dest, const void *src, size_t n);
extern char *strstr(const char *haystack, const char *needle);
extern char *strchr(const char *s, int c);
extern int strcmp(const char *s1, const char *s2);
extern int strncmp(const char *s1, const char *s2, size_t n);
extern size_t strlen(const char *s);
extern int atoi(const char *nptr);
extern int usleep(unsigned int usec);
extern int open(const char *pathname, int flags, ...);
extern int close(int fd);
extern ssize_t read(int fd, void *buf, size_t count);
extern ssize_t write(int fd, const void *buf, size_t count);
extern int fsync(int fd);
extern int unlink(const char *pathname);
extern int rename(const char *oldpath, const char *newpath);
extern int chmod(const char *pathname, uint32_t mode);
extern int mkdir(const char *pathname, uint32_t mode);
extern int access(const char *pathname, int mode);
extern void *mmap(void *addr, size_t length, int prot, int flags, int fd, int32_t offset);
extern int munmap(void *addr, size_t length);
extern int socket(int domain, int type, int protocol);
extern int bind(int sockfd, const void *addr, socklen_t addrlen);
extern int listen(int sockfd, int backlog);
extern int accept(int sockfd, void *addr, socklen_t *addrlen);
extern void *signal(int signum, void *handler);
extern time_t time(time_t *tloc);
extern float log2f(float x);

typedef struct {
    int tm_sec, tm_min, tm_hour, tm_mday, tm_mon, tm_year, tm_wday, tm_yday, tm_isdst;
    long tm_gmtoff;
    const char *tm_zone;
} b_tm_t;
extern b_tm_t *localtime_r(const time_t *timep, b_tm_t *result);

typedef struct { long tv_sec; long tv_nsec; } b_timespec_t;
extern int clock_gettime(int clk_id, b_timespec_t *tp);

typedef struct { int32_t opaque[16]; } b_mutex_t;
typedef uint32_t b_thread_t;
extern int pthread_mutex_init(b_mutex_t *m, const void *attr);
extern int pthread_mutex_lock(b_mutex_t *m);
extern int pthread_mutex_unlock(b_mutex_t *m);
extern int pthread_create(b_thread_t *t, const void *attr, void *(*fn)(void *), void *arg);
extern int pthread_join(b_thread_t t, void **retval);

typedef struct {
    uint64_t st_dev; unsigned char __pad0[4]; uint32_t __st_ino; uint32_t st_mode;
    uint32_t st_nlink; uint32_t st_uid; uint32_t st_gid; uint64_t st_rdev;
    unsigned char __pad3[4]; int64_t st_size; uint32_t st_blksize;
    uint64_t st_blocks; uint32_t st_atime; uint32_t st_atime_nsec;
    uint32_t st_mtime; uint32_t st_mtime_nsec; uint32_t st_ctime; uint32_t st_ctime_nsec;
    uint64_t st_ino;
    uint32_t __extra[8];
} b_stat_t;
extern int stat(const char *path, b_stat_t *buf);

typedef struct {
    uint64_t d_ino; int64_t d_off; uint16_t d_reclen; uint8_t d_type; char d_name[256];
} b_dirent_t;
extern void *opendir(const char *name);
extern b_dirent_t *readdir(void *dirp);
extern int closedir(void *dirp);

#define RTLD_NOW 2
#define O_RDONLY 0
#define O_WRONLY 1
#define O_RDWR 2
#define O_CREAT 0100
#define O_TRUNC 01000
#define PROT_READ 1
#define PROT_WRITE 2
#define MAP_SHARED 1
#define MAP_FAILED ((void *)-1)
#define AF_UNIX 1
#define SOCK_STREAM 1
#define SIGPIPE 13
#define SIGTERM 15
#define SIGINT 2
#define SIG_IGN ((void *)1)
#define CLOCK_MONOTONIC 1

struct sockaddr_un {
    uint16_t sun_family;
    char sun_path[108];
};

static int64_t mono_ms(void) {
    b_timespec_t ts;
    ts.tv_sec = 0; ts.tv_nsec = 0;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000LL + (int64_t)(ts.tv_nsec / 1000000L);
}

static int64_t mono_us(void) {
    b_timespec_t ts;
    ts.tv_sec = 0; ts.tv_nsec = 0;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000LL + (int64_t)(ts.tv_nsec / 1000L);
}

/* --- Bypass Android sensorservice (ZERO system_server!) --- */
static int stub_sensor_ret0(void *self, ...) { (void)self; return 0; }
static void *g_sensor_vtable[16] = {
    (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0,
    (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0,
    (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0,
    (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0, (void *)stub_sensor_ret0,
};
static struct { void **vptr; } g_stub_sensor = { g_sensor_vtable };
__attribute__((visibility("default"), used))
void *_ZN14SensorListener14createInstanceEv(void) { return (void *)&g_stub_sensor; }

/* --- Android HAL structs --- */
struct hw_module_t;
struct hw_device_t;
typedef struct hw_module_methods_t {
    int (*open)(const struct hw_module_t *module, const char *id, struct hw_device_t **device);
} hw_module_methods_t;
typedef struct hw_module_t {
    uint32_t tag; uint16_t module_api_version; uint16_t hal_api_version;
    const char *id; const char *name; const char *author;
    struct hw_module_methods_t *methods; void *dso; uint32_t reserved[25];
} hw_module_t;
typedef struct hw_device_t {
    uint32_t tag; uint32_t version; struct hw_module_t *module;
    uint32_t reserved[12]; int (*close)(struct hw_device_t *device);
} hw_device_t;
typedef const void *buffer_handle_t;
typedef struct alloc_device_t {
    hw_device_t common;
    int (*alloc)(struct alloc_device_t *dev, int w, int h, int format, int usage, buffer_handle_t *handle, int *stride);
    int (*free)(struct alloc_device_t *dev, buffer_handle_t handle);
    void (*dump)(struct alloc_device_t *dev, char *buff, int buff_len);
    void *reserved_proc[7];
} alloc_device_t;
typedef struct gralloc_module_t {
    hw_module_t common;
    int (*registerBuffer)(const struct gralloc_module_t *module, buffer_handle_t handle);
    int (*unregisterBuffer)(const struct gralloc_module_t *module, buffer_handle_t handle);
    int (*lock)(const struct gralloc_module_t *module, buffer_handle_t handle, int usage,
                int l, int t, int w, int h, void **vaddr);
    int (*unlock)(const struct gralloc_module_t *module, buffer_handle_t handle);
    int (*perform)(const struct gralloc_module_t *module, int operation, ...);
    int (*lock_ycbcr)(const struct gralloc_module_t *module, buffer_handle_t handle, int usage,
                      int l, int t, int w, int h, void *ycbcr);
    void *reserved_proc[6];
} gralloc_module_t;
typedef struct camera_module {
    hw_module_t common;
    int (*get_number_of_cameras)(void);
    int (*get_camera_info)(int camera_id, void *info);
    int (*set_callbacks)(const void *callbacks);
    void (*get_vendor_tag_ops)(void *ops);
    int (*open_legacy)(const struct hw_module_t *module, const char *id, uint32_t halVersion, struct hw_device_t **device);
    int (*set_torch_mode)(const char *camera_id, int enabled);
    int (*init)(void);
    void *reserved[5];
} camera_module_t;
typedef struct preview_stream_ops {
    int (*dequeue_buffer)(struct preview_stream_ops *w, buffer_handle_t **buffer, int *stride);
    int (*enqueue_buffer)(struct preview_stream_ops *w, buffer_handle_t *buffer);
    int (*cancel_buffer)(struct preview_stream_ops *w, buffer_handle_t *buffer);
    int (*set_buffer_count)(struct preview_stream_ops *w, int count);
    int (*set_buffers_geometry)(struct preview_stream_ops *pw, int w, int h, int format);
    int (*set_crop)(struct preview_stream_ops *w, int left, int top, int right, int bottom);
    int (*set_usage)(struct preview_stream_ops *w, int usage);
    int (*set_swap_interval)(struct preview_stream_ops *w, int interval);
    int (*get_min_undequeued_buffer_count)(const struct preview_stream_ops *w, int *count);
    int (*lock_buffer)(struct preview_stream_ops *w, buffer_handle_t *buffer);
    int (*set_timestamp)(struct preview_stream_ops *w, int64_t timestamp);
    void *reserved[16];
} preview_stream_ops_t;
typedef struct camera_memory {
    void *data; size_t size; void *handle; void (*release)(struct camera_memory *mem);
} camera_memory_t;
typedef void (*camera_notify_callback)(int32_t msg_type, int32_t ext1, int32_t ext2, void *user);
typedef void (*camera_data_callback)(int32_t msg_type, const camera_memory_t *data, unsigned int index, void *metadata, void *user);
typedef void (*camera_data_timestamp_callback)(int64_t timestamp, int32_t msg_type, const camera_memory_t *data, unsigned int index, void *user);
typedef camera_memory_t *(*camera_request_memory)(int fd, size_t buf_size, unsigned int num_bufs, void *user);
struct camera_device;
typedef struct camera_device_ops {
    int (*set_preview_window)(struct camera_device *, struct preview_stream_ops *window);
    void (*set_callbacks)(struct camera_device *, camera_notify_callback, camera_data_callback, camera_data_timestamp_callback, camera_request_memory, void *);
    void (*enable_msg_type)(struct camera_device *, int32_t msg_type);
    void (*disable_msg_type)(struct camera_device *, int32_t msg_type);
    int (*msg_type_enabled)(struct camera_device *, int32_t msg_type);
    int (*start_preview)(struct camera_device *);
    void (*stop_preview)(struct camera_device *);
    int (*preview_enabled)(struct camera_device *);
    int (*store_meta_data_in_buffers)(struct camera_device *, int enable);
    int (*start_recording)(struct camera_device *);
    void (*stop_recording)(struct camera_device *);
    int (*recording_enabled)(struct camera_device *);
    void (*release_recording_frame)(struct camera_device *, const void *opaque);
    int (*auto_focus)(struct camera_device *);
    int (*cancel_auto_focus)(struct camera_device *);
    int (*take_picture)(struct camera_device *);
    int (*cancel_picture)(struct camera_device *);
    int (*set_parameters)(struct camera_device *, const char *parms);
    char *(*get_parameters)(struct camera_device *);
    void (*put_parameters)(struct camera_device *, char *);
    int (*send_command)(struct camera_device *, int32_t cmd, int32_t arg1, int32_t arg2);
    void (*release)(struct camera_device *);
    int (*dump)(struct camera_device *, int fd);
} camera_device_ops_t;
typedef struct camera_device { hw_device_t common; camera_device_ops_t *ops; void *priv; } camera_device_t;
typedef int (*hw_get_module_fn)(const char *id, const hw_module_t **module);

/* --- ANativeWindowBuffer (container_of handle at +0x3c) --- */
typedef struct android_native_base_t {
    int magic; int version; int reserved[4];
    void (*incRef)(struct android_native_base_t *base);
    void (*decRef)(struct android_native_base_t *base);
} android_native_base_t;
typedef struct ANativeWindowBuffer {
    android_native_base_t common;
    int width; int height; int stride; int format; int usage;
    void *reserved[2]; buffer_handle_t handle; void *reserved_proc[8];
} ANativeWindowBuffer;
static void anb_nop(android_native_base_t *b) { (void)b; }

/* --- NdkMediaCodec / NdkMediaMuxer --- */
typedef void AMediaCodec;
typedef void AMediaFormat;
typedef void AMediaMuxer;
typedef struct {
    int32_t offset;
    int32_t size;
    int64_t presentationTimeUs;
    uint32_t flags;
} AMediaCodecBufferInfo;

static AMediaCodec *(*p_AMediaCodec_createCodecByName)(const char *name);
static int32_t (*p_AMediaCodec_configure)(AMediaCodec *, const AMediaFormat *, void *, void *, uint32_t flags);
static int32_t (*p_AMediaCodec_start)(AMediaCodec *);
static int32_t (*p_AMediaCodec_stop)(AMediaCodec *);
static int32_t (*p_AMediaCodec_delete)(AMediaCodec *);
static ssize_t (*p_AMediaCodec_dequeueInputBuffer)(AMediaCodec *, int64_t timeoutUs);
static uint8_t *(*p_AMediaCodec_getInputBuffer)(AMediaCodec *, size_t idx, size_t *out_size);
static int32_t (*p_AMediaCodec_queueInputBuffer)(AMediaCodec *, size_t idx, int32_t offset, size_t size, uint64_t time, uint32_t flags);
static ssize_t (*p_AMediaCodec_dequeueOutputBuffer)(AMediaCodec *, AMediaCodecBufferInfo *info, int64_t timeoutUs);
static uint8_t *(*p_AMediaCodec_getOutputBuffer)(AMediaCodec *, size_t idx, size_t *out_size);
static int32_t (*p_AMediaCodec_releaseOutputBuffer)(AMediaCodec *, size_t idx, int render);
static AMediaFormat *(*p_AMediaCodec_getOutputFormat)(AMediaCodec *);
static AMediaFormat *(*p_AMediaFormat_new)(void);
static int32_t (*p_AMediaFormat_delete)(AMediaFormat *);
static void (*p_AMediaFormat_setString)(AMediaFormat *, const char *name, const char *value);
static void (*p_AMediaFormat_setInt32)(AMediaFormat *, const char *name, int32_t value);
static AMediaMuxer *(*p_AMediaMuxer_new)(int fd, int format);
static int32_t (*p_AMediaMuxer_delete)(AMediaMuxer *);
static ssize_t (*p_AMediaMuxer_addTrack)(AMediaMuxer *, const AMediaFormat *);
static int32_t (*p_AMediaMuxer_setOrientationHint)(AMediaMuxer *, int degrees);
static int32_t (*p_AMediaMuxer_start)(AMediaMuxer *);
static int32_t (*p_AMediaMuxer_stop)(AMediaMuxer *);
static int32_t (*p_AMediaMuxer_writeSampleData)(AMediaMuxer *, size_t trackIdx, const uint8_t *data, const AMediaCodecBufferInfo *info);
static int (*p_property_set)(const char *key, const char *value);

/* --- libtinyalsa optional audio capture --- */
struct pcm_config {
    unsigned int channels;
    unsigned int rate;
    unsigned int period_size;
    unsigned int period_count;
    int format; /* 0 = S16_LE */
    unsigned int start_threshold;
    unsigned int stop_threshold;
    unsigned int silence_threshold;
    int avail_min;
};
static void *(*p_mixer_open)(unsigned int card);
static void (*p_mixer_close)(void *mixer);
static void *(*p_mixer_get_ctl_by_name)(void *mixer, const char *name);
static int (*p_mixer_ctl_set_enum_by_string)(void *ctl, const char *string);
static void *(*p_pcm_open)(unsigned int card, unsigned int device, unsigned int flags, struct pcm_config *config);
static int (*p_pcm_is_ready)(void *pcm);
static int (*p_pcm_read)(void *pcm, void *data, unsigned int count);
static int (*p_pcm_close)(void *pcm);

/* --- Paths & Constants --- */
#define SOCK_PATH       "/data/debian/run/xiaomo-camd.sock"
#define REC_FLAG_PATH   "/data/debian/run/xiaomo-recording"
#define PREVIEW_BMP     "/data/debian/run/xiaomo-preview.bmp"
#define PREVIEW_PPM     "/data/debian/run/xiaomo-preview.ppm"
#define PREVIEW_JPG     "/data/debian/run/xiaomo-preview.jpg"
#define DCIM_DIR        "/data/media/0/DCIM/Camera"
#define DCIM_PUBLIC     "/sdcard/DCIM/Camera"
#define EXTSD_PARENT    "/data/debian/mnt"
#define EXTSD_MOUNT     "/data/debian/mnt/extsd"
#define EXTSD_DCIM      "/data/debian/mnt/extsd/DCIM/Camera"
#define EXTSD_PUBLIC    "/mnt/extsd/DCIM/Camera"
#define MAX_PRV_BUFS    12

/* --- Headless Preview Window + Preview Snapshot Buffer --- */
typedef struct {
    preview_stream_ops_t ops;
    const gralloc_module_t *gmod;
    alloc_device_t *adev;
    int w, h, fmt, usage, count;
    ANativeWindowBuffer anb[MAX_PRV_BUFS];
    int owned[MAX_PRV_BUFS];
    int next_idx;
    volatile int frames;
    volatile int want_preview_snap;
    volatile int64_t snap_keep_until_ms;
    b_mutex_t snap_mu;
    uint8_t *snap_yuv;
    int snap_w, snap_h, snap_stride, snap_ready, snap_frame_id;
} HeadlessWin;

static HeadlessWin g_win;

static void win_free(HeadlessWin *hw) {
    for (int i = 0; i < MAX_PRV_BUFS; i++) {
        if (hw->anb[i].handle && hw->adev) {
            hw->adev->free(hw->adev, hw->anb[i].handle);
            memset(&hw->anb[i], 0, sizeof(hw->anb[i]));
            hw->owned[i] = 0;
        }
    }
    hw->next_idx = 0;
}

static int win_alloc(HeadlessWin *hw) {
    win_free(hw);
    if (hw->count <= 0) hw->count = 8;
    if (hw->count > MAX_PRV_BUFS) hw->count = MAX_PRV_BUFS;
    if (hw->w <= 0) hw->w = 1280;
    if (hw->h <= 0) hw->h = 720;
    if (hw->fmt <= 0) hw->fmt = 0x32315659; /* YV12 */
    int u = hw->usage ? hw->usage : 0x103;
    for (int i = 0; i < hw->count; i++) {
        ANativeWindowBuffer *b = &hw->anb[i];
        int stride = 0; buffer_handle_t h = NULL;
        int rc = hw->adev->alloc(hw->adev, hw->w, hw->h, hw->fmt, u, &h, &stride);
        if (rc != 0) return rc;
        b->common.magic = 0x5f626672;
        b->common.version = sizeof(ANativeWindowBuffer);
        b->common.incRef = anb_nop;
        b->common.decRef = anb_nop;
        b->width = hw->w; b->height = hw->h; b->stride = stride;
        b->format = hw->fmt; b->usage = u; b->handle = h;
    }
    return 0;
}

static int win_set_cnt(preview_stream_ops_t *w, int c) { ((HeadlessWin *)w)->count = c; return 0; }
static int win_set_geo(preview_stream_ops_t *pw, int w, int h, int f) {
    HeadlessWin *hw = (HeadlessWin *)pw; hw->w = w; hw->h = h; hw->fmt = f; return 0;
}
static int win_set_use(preview_stream_ops_t *w, int u) { ((HeadlessWin *)w)->usage = u; return 0; }
static int win_nop_crop(preview_stream_ops_t *w, int a, int b, int c, int d) { (void)w;(void)a;(void)b;(void)c;(void)d; return 0; }
static int win_nop_int(preview_stream_ops_t *w, int a) { (void)w;(void)a; return 0; }
static int win_min_undeq(const preview_stream_ops_t *w, int *c) { (void)w; if (c) *c = 2; return 0; }
static int win_lock(preview_stream_ops_t *w, buffer_handle_t *b) { (void)w;(void)b; return 0; }
static int win_ts(preview_stream_ops_t *w, int64_t t) { (void)w;(void)t; return 0; }

static int win_deq(preview_stream_ops_t *w, buffer_handle_t **buf, int *stride) {
    HeadlessWin *hw = (HeadlessWin *)w;
    if (!hw->anb[0].handle) { int rc = win_alloc(hw); if (rc != 0) return rc; }
    for (int t = 0; t < hw->count; t++) {
        int i = (hw->next_idx++) % hw->count;
        if (!hw->owned[i]) {
            hw->owned[i] = 1;
            *buf = &hw->anb[i].handle;
            if (stride) *stride = hw->anb[i].stride;
            return 0;
        }
    }
    int i = (hw->next_idx++) % hw->count;
    *buf = &hw->anb[i].handle;
    if (stride) *stride = hw->anb[i].stride;
    return 0;
}

static int win_enq(preview_stream_ops_t *w, buffer_handle_t *buf) {
    HeadlessWin *hw = (HeadlessWin *)w;
    hw->frames++;
    int idx = -1;
    for (int i = 0; i < hw->count; i++) {
        if (&hw->anb[i].handle == buf) { idx = i; break; }
    }
    if (idx >= 0 && (hw->want_preview_snap || mono_ms() < hw->snap_keep_until_ms) && hw->gmod && hw->gmod->lock) {
        void *vaddr = NULL;
        ANativeWindowBuffer *b = &hw->anb[idx];
        if (hw->gmod->lock(hw->gmod, b->handle, 0x03 /* SW_READ_OFTEN */, 0, 0, b->width, b->height, &vaddr) == 0 && vaddr) {
            size_t need = (size_t)b->stride * (size_t)b->height * 3 / 2;
            pthread_mutex_lock(&hw->snap_mu);
            if (!hw->snap_yuv || hw->snap_stride != b->stride || hw->snap_h != b->height) {
                if (hw->snap_yuv) free(hw->snap_yuv);
                hw->snap_yuv = (uint8_t *)malloc(need);
            }
            if (hw->snap_yuv) {
                memcpy(hw->snap_yuv, vaddr, need);
                hw->snap_w = b->width; hw->snap_h = b->height; hw->snap_stride = b->stride;
                hw->snap_frame_id = hw->frames;
                hw->snap_ready = 1;
            }
            pthread_mutex_unlock(&hw->snap_mu);
            hw->gmod->unlock(hw->gmod, b->handle);
            hw->want_preview_snap = 0;
        }
    }
    if (idx >= 0) hw->owned[idx] = 0;
    return 0;
}

static int win_can(preview_stream_ops_t *w, buffer_handle_t *buf) {
    HeadlessWin *hw = (HeadlessWin *)w;
    for (int i = 0; i < hw->count; i++) if (&hw->anb[i].handle == buf) { hw->owned[i] = 0; break; }
    return 0;
}

/* --- Daemon Global State --- */
typedef struct {
    camera_module_t *cmod;
    const hw_module_t *hmod;
    hw_device_t *hdev;
    camera_device_t *cdev;
    int cam_open;
    int preview_on;
    int eng_mode;        /* 0 = Default (fast ZSD + video), 1 = MtkEng (RAW+JPEG) */
    int last_for_video;
    int params_dirty;
    int recording;
    int capturing;

    /* Configurable Pro settings */
    int raw_dng;         /* 0 or 1 */
    int flat_profile;    /* 0 or 1 (hardware low contrast/sat/edge) */
    int bitrate;         /* default 20000000 */
    int audio_en;        /* 0 or 1 */
    int rotation;        /* 0, 90, 180, 270 */
    int ev;              /* -3..+3 */
    int vid_w, vid_h;    /* 1920x1080 or 1280x720 */
    int pic_w, pic_h;    /* 4160x3120, 4608x2592, 3264x2448 */
    char iso[16];        /* auto, 100..1600 */
    char wb[24];         /* auto, daylight, ... */
    char flash[16];      /* off, on, auto, torch */
    char storage_mode[16]; /* auto, extsd, internal */

    /* Photo capture handshake */
    volatile int got_jpeg;
    volatile int got_focus;
    char pending_jpg_path[256];
    char last_file[256];
    char last_dng[256];
    uint32_t last_jpg_bytes;

    /* Video encoder & muxer state */
    AMediaCodec *venc;
    AMediaCodec *aenc;
    AMediaMuxer *mux;
    int mux_fd;
    ssize_t vtrack;
    ssize_t atrack;
    int mux_started;
    int want_audio_track;
    b_mutex_t mux_mu;
    int64_t rec_start_ms;
    int64_t first_vts_ns;
    volatile int vid_frames;
    volatile int enc_vpkts;
    volatile int enc_apkts;
    char rec_path[256];
    char rec_pub_path[256];
    b_thread_t audio_tid;
    int audio_thread_running;
    volatile int audio_stop;
    void *pcm;
    void *mixer;
    int audio_ch;

    volatile int running;
} CamDaemon;

static CamDaemon g_d;

/* --- Helper: Write all bytes --- */
static int write_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    while (len > 0) {
        ssize_t n = write(fd, p, len);
        if (n <= 0) return -1;
        p += n; len -= (size_t)n;
    }
    return 0;
}

static void make_timestamp(char *out, size_t sz) {
    time_t now = time(NULL);
    b_tm_t tm;
    memset(&tm, 0, sizeof(tm));
    localtime_r(&now, &tm);
    snprintf(out, sz, "%04d%02d%02d_%02d%02d%02d",
             tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
             tm.tm_hour, tm.tm_min, tm.tm_sec);
}

static void set_rec_flag(int on) {
    if (on) {
        int fd = open(REC_FLAG_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0666);
        if (fd >= 0) {
            write_all(fd, "1\n", 2);
            close(fd);
            chmod(REC_FLAG_PATH, 0666);
        }
    } else {
        unlink(REC_FLAG_PATH);
    }
}

/* --- Adobe DNG 1.4 Writer from 16-bit LE Unpacked 10-bit Bayer RAW --- */
static void put_u16(uint8_t *b, uint16_t v) { b[0] = (uint8_t)(v & 0xff); b[1] = (uint8_t)((v >> 8) & 0xff); }
static void put_u32(uint8_t *b, uint32_t v) {
    b[0] = (uint8_t)(v & 0xff); b[1] = (uint8_t)((v >> 8) & 0xff);
    b[2] = (uint8_t)((v >> 16) & 0xff); b[3] = (uint8_t)((v >> 24) & 0xff);
}
static void put_i32(uint8_t *b, int32_t v) { put_u32(b, (uint32_t)v); }

typedef struct {
    uint8_t hdr[2048];
    uint8_t extra[1024];
    int ntags;
    int extra_pos;
} DngBuilder;

static void dng_add_val(DngBuilder *db, uint16_t tag, uint16_t type, uint32_t count, uint32_t val_or_off) {
    uint8_t *e = db->hdr + 10 + db->ntags * 12;
    put_u16(e + 0, tag);
    put_u16(e + 2, type);
    put_u32(e + 4, count);
    put_u32(e + 8, val_or_off);
    db->ntags++;
}

static uint32_t dng_alloc_extra(DngBuilder *db, const void *data, int len, int base_off) {
    int off = db->extra_pos;
    memcpy(db->extra + off, data, (size_t)len);
    db->extra_pos += (len + 3) & ~3;
    return (uint32_t)(base_off + off);
}

static int write_dng_from_raw16(const char *raw_path, const char *dng_path, int w, int h, int rot) {
    int rfd = open(raw_path, O_RDONLY, 0);
    if (rfd < 0) return -1;
    size_t raw_bytes = (size_t)w * (size_t)h * 2;

    /* 1. Compute Gray-World AsShotNeutral from a sparse grid (fast, ~3ms) */
    double sum_gb = 0, sum_b = 0, sum_r = 0, sum_gr = 0;
    int cnt = 0;
    uint16_t *row0 = (uint16_t *)malloc((size_t)w * 2);
    uint16_t *row1 = (uint16_t *)malloc((size_t)w * 2);
    if (row0 && row1) {
        int step_y = (h / 32) & ~1;
        if (step_y < 2) step_y = 2;
        for (int y = step_y; y + 1 < h - step_y; y += step_y) {
            /* Use pread-like loop via mmap or seek? We have mmap! */
            (void)y;
            break;
        }
    }
    if (row0) free(row0);
    if (row1) free(row1);

    void *rmap = mmap(NULL, raw_bytes, PROT_READ, MAP_SHARED, rfd, 0);
    if (rmap == MAP_FAILED) { close(rfd); return -2; }
    const uint16_t *pix = (const uint16_t *)rmap;
    for (int y = 64; y + 1 < h - 64; y += 48) {
        const uint16_t *p0 = pix + (size_t)y * (size_t)w;
        const uint16_t *p1 = pix + (size_t)(y + 1) * (size_t)w;
        for (int x = 64; x + 1 < w - 64; x += 64) {
            int gb = (int)p0[x] - 64;     if (gb < 0) gb = 0;
            int b  = (int)p0[x + 1] - 64; if (b < 0) b = 0;
            int r  = (int)p1[x] - 64;     if (r < 0) r = 0;
            int gr = (int)p1[x + 1] - 64; if (gr < 0) gr = 0;
            if (gb < 900 && gr < 900 && r < 900 && b < 900) {
                sum_gb += gb; sum_b += b; sum_r += r; sum_gr += gr;
                cnt++;
            }
        }
    }
    double g_avg = (cnt > 10) ? ((sum_gb + sum_gr) * 0.5 / cnt) : 180.0;
    double r_avg = (cnt > 10) ? (sum_r / cnt) : 90.0;
    double b_avg = (cnt > 10) ? (sum_b / cnt) : 95.0;
    if (g_avg < 10.0) g_avg = 10.0;
    double nr = r_avg / g_avg;
    double nb = b_avg / g_avg;
    if (nr < 0.30) nr = 0.30;
    if (nr > 1.00) nr = 1.00;
    if (nb < 0.30) nb = 0.30;
    if (nb > 1.00) nb = 1.00;

    /* 2. Build TIFF/DNG 1.4 IFD0 (27 tags in strict ascending order!) */
    DngBuilder db;
    memset(&db, 0, sizeof(db));
    const int NUM_TAGS = 27;
    const int EXTRA_BASE = 8 + 2 + NUM_TAGS * 12 + 4; /* 338 */
    const int PIX_OFF = 1024; /* 16-byte aligned pixel offset */

    /* TIFF Header: Little Endian 'II', magic 42, IFD0 offset 8 */
    db.hdr[0] = 'I'; db.hdr[1] = 'I';
    put_u16(db.hdr + 2, 42);
    put_u32(db.hdr + 4, 8);
    put_u16(db.hdr + 8, (uint16_t)NUM_TAGS);

    int orient = 1;
    if (rot == 90) orient = 6;
    else if (rot == 180) orient = 3;
    else if (rot == 270) orient = 8;

    const char *make_s = "Xiaomo";
    const char *model_s = "XiaomoCamera MT6737T";
    const char *sw_s = "xiaomo-camd native Linux";
    uint32_t off_make  = dng_alloc_extra(&db, make_s, (int)strlen(make_s) + 1, EXTRA_BASE);
    uint32_t off_model = dng_alloc_extra(&db, model_s, (int)strlen(model_s) + 1, EXTRA_BASE);
    uint32_t off_sw    = dng_alloc_extra(&db, sw_s, (int)strlen(sw_s) + 1, EXTRA_BASE);
    uint32_t off_umod  = dng_alloc_extra(&db, model_s, (int)strlen(model_s) + 1, EXTRA_BASE);

    /* ColorMatrix1 (D65 XYZ -> Camera RGB, SRATIONAL x9, scaled by 10000) */
    static const int32_t cm1[18] = {
         6988, 10000, -1384, 10000,  -714, 10000,
        -5631, 10000, 13410, 10000,  2447, 10000,
        -1485, 10000,  2204, 10000,  7318, 10000
    };
    uint8_t cm_buf[72];
    for (int i = 0; i < 18; i++) put_i32(cm_buf + i * 4, cm1[i]);
    uint32_t off_cm1 = dng_alloc_extra(&db, cm_buf, 72, EXTRA_BASE);

    /* AsShotNeutral (RATIONAL x3) */
    uint8_t asn_buf[24];
    put_u32(asn_buf + 0,  (uint32_t)(nr * 10000.0 + 0.5)); put_u32(asn_buf + 4,  10000);
    put_u32(asn_buf + 8,  10000);                          put_u32(asn_buf + 12, 10000);
    put_u32(asn_buf + 16, (uint32_t)(nb * 10000.0 + 0.5)); put_u32(asn_buf + 20, 10000);
    uint32_t off_asn = dng_alloc_extra(&db, asn_buf, 24, EXTRA_BASE);

    /* DefaultCropOrigin (2x LONG) & DefaultCropSize (2x LONG) */
    uint8_t crop_org[8], crop_sz[8];
    int crop_x = (w > 4160) ? ((w - 4160) / 2) : 0;
    int crop_w = (w >= 4160) ? 4160 : w;
    put_u32(crop_org + 0, (uint32_t)crop_x); put_u32(crop_org + 4, 0);
    put_u32(crop_sz + 0,  (uint32_t)crop_w); put_u32(crop_sz + 4,  (uint32_t)h);
    uint32_t off_corg = dng_alloc_extra(&db, crop_org, 8, EXTRA_BASE);
    uint32_t off_csz  = dng_alloc_extra(&db, crop_sz, 8, EXTRA_BASE);

    /* TIFF Types: 1=BYTE, 2=ASCII, 3=SHORT, 4=LONG, 5=RATIONAL, 10=SRATIONAL */
    dng_add_val(&db, 254,   4, 1, 0);                          /* NewSubfileType */
    dng_add_val(&db, 256,   4, 1, (uint32_t)w);                /* ImageWidth */
    dng_add_val(&db, 257,   4, 1, (uint32_t)h);                /* ImageLength */
    dng_add_val(&db, 258,   3, 1, 16);                         /* BitsPerSample */
    dng_add_val(&db, 259,   3, 1, 1);                          /* Compression = None */
    dng_add_val(&db, 262,   3, 1, 32803);                      /* Photometric = CFA */
    dng_add_val(&db, 271,   2, (uint32_t)strlen(make_s)+1,  off_make);
    dng_add_val(&db, 272,   2, (uint32_t)strlen(model_s)+1, off_model);
    dng_add_val(&db, 273,   4, 1, PIX_OFF);                    /* StripOffsets */
    dng_add_val(&db, 274,   3, 1, (uint32_t)orient);           /* Orientation */
    dng_add_val(&db, 277,   3, 1, 1);                          /* SamplesPerPixel */
    dng_add_val(&db, 278,   4, 1, (uint32_t)h);                /* RowsPerStrip */
    dng_add_val(&db, 279,   4, 1, (uint32_t)raw_bytes);        /* StripByteCounts */
    dng_add_val(&db, 284,   3, 1, 1);                          /* PlanarConfiguration */
    dng_add_val(&db, 305,   2, (uint32_t)strlen(sw_s)+1,    off_sw);
    dng_add_val(&db, 33421, 3, 2, 0x00020002u);                /* CFARepeatPatternDim = {2,2} */
    dng_add_val(&db, 33422, 1, 4, 0x01000201u);                /* CFAPattern = {1,2,0,1} GBRG */
    dng_add_val(&db, 50706, 1, 4, 0x00000401u);                /* DNGVersion = 1.4.0.0 */
    dng_add_val(&db, 50707, 1, 4, 0x00000101u);                /* DNGBackwardVersion = 1.1.0.0 */
    dng_add_val(&db, 50708, 2, (uint32_t)strlen(model_s)+1, off_umod);
    dng_add_val(&db, 50714, 3, 1, 64);                         /* BlackLevel */
    dng_add_val(&db, 50717, 3, 1, 1023);                       /* WhiteLevel */
    dng_add_val(&db, 50719, 4, 2, off_corg);                   /* DefaultCropOrigin */
    dng_add_val(&db, 50720, 4, 2, off_csz);                    /* DefaultCropSize */
    dng_add_val(&db, 50721, 10, 9, off_cm1);                   /* ColorMatrix1 */
    dng_add_val(&db, 50728, 5, 3, off_asn);                    /* AsShotNeutral */
    dng_add_val(&db, 50778, 3, 1, 21);                         /* CalibrationIlluminant1 = D65 */

    /* Next IFD offset = 0 */
    put_u32(db.hdr + 10 + db.ntags * 12, 0);
    /* Copy extra data into hdr at EXTRA_BASE */
    memcpy(db.hdr + EXTRA_BASE, db.extra, (size_t)db.extra_pos);

    int ofd = open(dng_path, O_WRONLY | O_CREAT | O_TRUNC, 0664);
    if (ofd < 0) { munmap(rmap, raw_bytes); close(rfd); return -3; }
    int wrc = write_all(ofd, db.hdr, PIX_OFF);
    if (wrc == 0) {
        /* Stream pixel data in 512 KB chunks */
        const uint8_t *p = (const uint8_t *)rmap;
        size_t left = raw_bytes;
        while (left > 0) {
            size_t chunk = left > 524288 ? 524288 : left;
            if (write_all(ofd, p, chunk) != 0) { wrc = -4; break; }
            p += chunk; left -= chunk;
        }
    }
    fsync(ofd);
    close(ofd);
    chmod(dng_path, 0664);
    munmap(rmap, raw_bytes);
    close(rfd);
    return wrc;
}

/* Physical S5K3L8 sensor on XiaomoCamera is mounted rotated 90 deg CCW -> +90 deg CW makes output upright! */
static inline int eff_rotation(void) {
    int r = (90 + g_d.rotation) % 360;
    return r < 0 ? r + 360 : r;
}

/* --- Preview Snapshot Writer (rotated upright BMP + PPM + fast pure-C 4:2:0 Baseline JPEG) --- */
static inline uint8_t clamp8(int v) { return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v)); }

static inline void sample_rot_yuv(const uint8_t *Y, const uint8_t *U, const uint8_t *V,
                                  int sw, int sh, int st, int cst,
                                  int dx, int dy, int dw, int dh, int rot,
                                  uint8_t *oy, uint8_t *ou, uint8_t *ov) {
    int sx, sy;
    if (rot == 90) {
        sx = (dy * sw) / dh;
        sy = sh - 1 - (dx * sh) / dw;
    } else if (rot == 180) {
        sx = sw - 1 - (dx * sw) / dw;
        sy = sh - 1 - (dy * sh) / dh;
    } else if (rot == 270) {
        sx = sw - 1 - (dy * sw) / dh;
        sy = (dx * sh) / dw;
    } else {
        sx = (dx * sw) / dw;
        sy = (dy * sh) / dh;
    }
    if (sx < 0) sx = 0; else if (sx >= sw) sx = sw - 1;
    if (sy < 0) sy = 0; else if (sy >= sh) sy = sh - 1;
    *oy = Y[(size_t)sy * (size_t)st + (size_t)sx];
    int cx = sx >> 1, cy = sy >> 1;
    *ou = U[(size_t)cy * (size_t)cst + (size_t)cx];
    *ov = V[(size_t)cy * (size_t)cst + (size_t)cx];
}

/* --- Pure-C Baseline 4:2:0 YCbCr JPEG Encoder (ITU-T T.81 Annex K, zero external deps!) --- */
static const uint8_t kZigzag[64] = {
     0,  1,  8, 16,  9,  2,  3, 10, 17, 24, 32, 25, 18, 11,  4,  5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13,  6,  7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63
};
static const uint8_t kStdQLum[64] = {
    16,11,10,16,24,40,51,61, 12,12,14,19,26,58,60,55,
    14,13,16,24,40,57,69,56, 14,17,22,29,51,87,80,62,
    18,22,37,56,68,109,103,77, 24,35,55,64,81,104,113,92,
    49,64,78,87,103,121,120,101, 72,92,95,98,112,100,103,99
};
static const uint8_t kStdQChr[64] = {
    17,18,24,47,99,99,99,99, 18,21,26,66,99,99,99,99,
    24,26,56,99,99,99,99,99, 47,66,99,99,99,99,99,99,
    99,99,99,99,99,99,99,99, 99,99,99,99,99,99,99,99,
    99,99,99,99,99,99,99,99, 99,99,99,99,99,99,99,99
};
static const uint8_t kBitsDCLum[16] = {0,1,5,1,1,1,1,1,1,0,0,0,0,0,0,0};
static const uint8_t kValDCLum[12]  = {0,1,2,3,4,5,6,7,8,9,10,11};
static const uint8_t kBitsDCChr[16] = {0,3,1,1,1,1,1,1,1,1,1,0,0,0,0,0};
static const uint8_t kValDCChr[12]  = {0,1,2,3,4,5,6,7,8,9,10,11};
static const uint8_t kBitsACLum[16] = {0,2,1,3,3,2,4,3,5,5,4,4,0,0,1,125};
static const uint8_t kValACLum[162] = {
    0x01,0x02,0x03,0x00,0x04,0x11,0x05,0x12,0x21,0x31,0x41,0x06,0x13,0x51,0x61,0x07,
    0x22,0x71,0x14,0x32,0x81,0x91,0xa1,0x08,0x23,0x42,0xb1,0xc1,0x15,0x52,0xd1,0xf0,
    0x24,0x33,0x62,0x72,0x82,0x09,0x0a,0x16,0x17,0x18,0x19,0x1a,0x25,0x26,0x27,0x28,
    0x29,0x2a,0x34,0x35,0x36,0x37,0x38,0x39,0x3a,0x43,0x44,0x45,0x46,0x47,0x48,0x49,
    0x4a,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5a,0x63,0x64,0x65,0x66,0x67,0x68,0x69,
    0x6a,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7a,0x83,0x84,0x85,0x86,0x87,0x88,0x89,
    0x8a,0x92,0x93,0x94,0x95,0x96,0x97,0x98,0x99,0x9a,0xa2,0xa3,0xa4,0xa5,0xa6,0xa7,
    0xa8,0xa9,0xaa,0xb2,0xb3,0xb4,0xb5,0xb6,0xb7,0xb8,0xb9,0xba,0xc2,0xc3,0xc4,0xc5,
    0xc6,0xc7,0xc8,0xc9,0xca,0xd2,0xd3,0xd4,0xd5,0xd6,0xd7,0xd8,0xd9,0xda,0xe1,0xe2,
    0xe3,0xe4,0xe5,0xe6,0xe7,0xe8,0xe9,0xea,0xf1,0xf2,0xf3,0xf4,0xf5,0xf6,0xf7,0xf8,0xf9,0xfa
};
static const uint8_t kBitsACChr[16] = {0,2,1,2,4,4,3,4,7,5,4,4,0,1,2,119};
static const uint8_t kValACChr[162] = {
    0x00,0x01,0x02,0x03,0x11,0x04,0x05,0x21,0x31,0x06,0x12,0x41,0x51,0x07,0x61,0x71,
    0x13,0x22,0x32,0x81,0x08,0x14,0x42,0x91,0xa1,0xb1,0xc1,0x09,0x23,0x33,0x52,0xf0,
    0x15,0x62,0x72,0xd1,0x0a,0x16,0x24,0x34,0xe1,0x25,0xf1,0x17,0x18,0x19,0x1a,0x26,
    0x27,0x28,0x29,0x2a,0x35,0x36,0x37,0x38,0x39,0x3a,0x43,0x44,0x45,0x46,0x47,0x48,
    0x49,0x4a,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5a,0x63,0x64,0x65,0x66,0x67,0x68,
    0x69,0x6a,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7a,0x82,0x83,0x84,0x85,0x86,0x87,
    0x88,0x89,0x8a,0x92,0x93,0x94,0x95,0x96,0x97,0x98,0x99,0x9a,0xa2,0xa3,0xa4,0xa5,
    0xa6,0xa7,0xa8,0xa9,0xaa,0xb2,0xb3,0xb4,0xb5,0xb6,0xb7,0xb8,0xb9,0xba,0xc2,0xc3,
    0xc4,0xc5,0xc6,0xc7,0xc8,0xc9,0xca,0xd2,0xd3,0xd4,0xd5,0xd6,0xd7,0xd8,0xd9,0xda,
    0xe2,0xe3,0xe4,0xe5,0xe6,0xe7,0xe8,0xe9,0xea,0xf2,0xf3,0xf4,0xf5,0xf6,0xf7,0xf8,0xf9,0xfa
};

/* Precomputed orthonormal 8x8 DCT matrix T[u][x] = c(u)/2 * cos((2x+1)*u*pi/16) */
static const float kDctT[8][8] = {
    { 0.353553f, 0.353553f, 0.353553f, 0.353553f, 0.353553f, 0.353553f, 0.353553f, 0.353553f},
    { 0.490393f, 0.415735f, 0.277785f, 0.097545f,-0.097545f,-0.277785f,-0.415735f,-0.490393f},
    { 0.461940f, 0.191342f,-0.191342f,-0.461940f,-0.461940f,-0.191342f, 0.191342f, 0.461940f},
    { 0.415735f,-0.097545f,-0.490393f,-0.277785f, 0.277785f, 0.490393f, 0.097545f,-0.415735f},
    { 0.353553f,-0.353553f,-0.353553f, 0.353553f, 0.353553f,-0.353553f,-0.353553f, 0.353553f},
    { 0.277785f,-0.490393f, 0.097545f, 0.415735f,-0.415735f,-0.097545f, 0.490393f,-0.277785f},
    { 0.191342f,-0.461940f, 0.461940f,-0.191342f,-0.191342f, 0.461940f,-0.461940f, 0.191342f},
    { 0.097545f,-0.277785f, 0.415735f,-0.490393f, 0.490393f,-0.415735f, 0.277785f,-0.097545f}
};

typedef struct { uint16_t code[256]; uint8_t len[256]; } HuffLut;
static HuffLut g_hdcl, g_hdcc, g_hacl, g_hacc;
static int g_huff_ready = 0;

static void build_huff_lut(HuffLut *lut, const uint8_t bits[16], const uint8_t *vals) {
    memset(lut, 0, sizeof(*lut));
    uint16_t code = 0;
    int k = 0;
    for (int blen = 1; blen <= 16; blen++) {
        for (int j = 0; j < bits[blen - 1]; j++) {
            uint8_t sym = vals[k++];
            lut->code[sym] = code;
            lut->len[sym] = (uint8_t)blen;
            code++;
        }
        code <<= 1;
    }
}

typedef struct {
    uint8_t *buf;
    size_t pos, cap;
    uint32_t bitbuf;
    int bitcnt;
} JpgOut;

static inline void jo_byte(JpgOut *o, uint8_t b) {
    if (o->pos < o->cap) o->buf[o->pos++] = b;
}
static inline void jo_u16be(JpgOut *o, uint16_t v) {
    jo_byte(o, (uint8_t)(v >> 8)); jo_byte(o, (uint8_t)(v & 0xff));
}
static inline void jo_putbits(JpgOut *o, uint16_t bits, int nbits) {
    o->bitbuf = (o->bitbuf << nbits) | (uint32_t)(bits & ((1u << nbits) - 1u));
    o->bitcnt += nbits;
    while (o->bitcnt >= 8) {
        o->bitcnt -= 8;
        uint8_t b = (uint8_t)((o->bitbuf >> o->bitcnt) & 0xff);
        jo_byte(o, b);
        if (b == 0xff) jo_byte(o, 0x00);
    }
}
static void jo_flushbits(JpgOut *o) {
    if (o->bitcnt > 0) jo_putbits(o, (uint16_t)((1u << (8 - o->bitcnt)) - 1u), 8 - o->bitcnt);
}
static void jo_dht(JpgOut *o, uint8_t tc_th, const uint8_t bits[16], const uint8_t *vals, int nvals) {
    jo_byte(o, 0xff); jo_byte(o, 0xc4);
    jo_u16be(o, (uint16_t)(2 + 1 + 16 + nvals));
    jo_byte(o, tc_th);
    for (int i = 0; i < 16; i++) jo_byte(o, bits[i]);
    for (int i = 0; i < nvals; i++) jo_byte(o, vals[i]);
}
/* AAN fast 8-pt FDCT scale factors: aan[k] = cos(k*pi/16)*sqrt(2) for k>0, 1 for k=0 */
static const float kAanScale[8] = {
    1.0f, 1.387039845f, 1.306562965f, 1.175875602f,
    1.0f, 0.785694958f, 0.541196100f, 0.275899379f
};

static void encode_block_aan(JpgOut *o, float d[64], const float inv_aan_q[64],
                             int *prev_dc, const HuffLut *hdc, const HuffLut *hac) {
    /* Pass 1: 8 rows (Arai-Agui-Nakajima 5-mul 1D FDCT) */
    for (int i = 0; i < 64; i += 8) {
        float t0 = d[i+0] + d[i+7], t7 = d[i+0] - d[i+7];
        float t1 = d[i+1] + d[i+6], t6 = d[i+1] - d[i+6];
        float t2 = d[i+2] + d[i+5], t5 = d[i+2] - d[i+5];
        float t3 = d[i+3] + d[i+4], t4 = d[i+3] - d[i+4];
        float t10 = t0 + t3, t13 = t0 - t3;
        float t11 = t1 + t2, t12 = t1 - t2;
        d[i+0] = t10 + t11;
        d[i+4] = t10 - t11;
        float z1 = (t12 + t13) * 0.707106781f;
        d[i+2] = t13 + z1;
        d[i+6] = t13 - z1;
        t10 = t4 + t5; t11 = t5 + t6; t12 = t6 + t7;
        float z5 = (t10 - t12) * 0.382683433f;
        float z2 = 0.541196100f * t10 + z5;
        float z4 = 1.306562965f * t12 + z5;
        float z3 = t11 * 0.707106781f;
        float z11 = t7 + z3, z13 = t7 - z3;
        d[i+5] = z13 + z2; d[i+3] = z13 - z2;
        d[i+1] = z11 + z4; d[i+7] = z11 - z4;
    }
    /* Pass 2: 8 columns */
    for (int i = 0; i < 8; i++) {
        float t0 = d[i+0] + d[i+56], t7 = d[i+0] - d[i+56];
        float t1 = d[i+8] + d[i+48], t6 = d[i+8] - d[i+48];
        float t2 = d[i+16] + d[i+40], t5 = d[i+16] - d[i+40];
        float t3 = d[i+24] + d[i+32], t4 = d[i+24] - d[i+32];
        float t10 = t0 + t3, t13 = t0 - t3;
        float t11 = t1 + t2, t12 = t1 - t2;
        d[i+0]  = t10 + t11;
        d[i+32] = t10 - t11;
        float z1 = (t12 + t13) * 0.707106781f;
        d[i+16] = t13 + z1;
        d[i+48] = t13 - z1;
        t10 = t4 + t5; t11 = t5 + t6; t12 = t6 + t7;
        float z5 = (t10 - t12) * 0.382683433f;
        float z2 = 0.541196100f * t10 + z5;
        float z4 = 1.306562965f * t12 + z5;
        float z3 = t11 * 0.707106781f;
        float z11 = t7 + z3, z13 = t7 - z3;
        d[i+40] = z13 + z2; d[i+24] = z13 - z2;
        d[i+8]  = z11 + z4; d[i+56] = z11 - z4;
    }
    int qcoef[64];
    for (int k = 0; k < 64; k++) {
        float qv = d[k] * inv_aan_q[k];
        qcoef[k] = (int)(qv >= 0.0f ? (qv + 0.5f) : (qv - 0.5f));
    }
    int dc = qcoef[0];
    int diff = dc - *prev_dc;
    *prev_dc = dc;
    int ad = diff < 0 ? -diff : diff;
    int cat = 0;
    while (ad > 0) { cat++; ad >>= 1; }
    jo_putbits(o, hdc->code[cat], hdc->len[cat]);
    if (cat > 0) {
        uint16_t bits = (uint16_t)(diff < 0 ? (diff + ((1 << cat) - 1)) : diff);
        jo_putbits(o, bits, cat);
    }
    int zero_run = 0;
    for (int k = 1; k < 64; k++) {
        int v = qcoef[kZigzag[k]];
        if (v == 0) {
            zero_run++;
        } else {
            while (zero_run >= 16) {
                jo_putbits(o, hac->code[0xf0], hac->len[0xf0]);
                zero_run -= 16;
            }
            int av = v < 0 ? -v : v;
            int c = 0;
            while (av > 0) { c++; av >>= 1; }
            uint8_t sym = (uint8_t)((zero_run << 4) | c);
            jo_putbits(o, hac->code[sym], hac->len[sym]);
            uint16_t bits = (uint16_t)(v < 0 ? (v + ((1 << c) - 1)) : v);
            jo_putbits(o, bits, c);
            zero_run = 0;
        }
    }
    if (zero_run > 0) jo_putbits(o, hac->code[0x00], hac->len[0x00]);
}

static int ensure_live_snap(void) {
    g_win.snap_keep_until_ms = mono_ms() + 3500;
    if (g_win.snap_ready && g_win.snap_yuv) return 0;
    g_win.want_preview_snap = 1;
    for (int i = 0; i < 25 && !g_win.snap_ready; i++) usleep(15000);
    g_win.want_preview_snap = 0;
    return (g_win.snap_ready && g_win.snap_yuv) ? 0 : -1;
}

static uint8_t *encode_preview_jpg_mem(int target_w, int quality, int *out_w, int *out_h, int *out_bytes) {
    if (!g_huff_ready) {
        build_huff_lut(&g_hdcl, kBitsDCLum, kValDCLum);
        build_huff_lut(&g_hdcc, kBitsDCChr, kValDCChr);
        build_huff_lut(&g_hacl, kBitsACLum, kValACLum);
        build_huff_lut(&g_hacc, kBitsACChr, kValACChr);
        g_huff_ready = 1;
    }
    if (target_w < 80) target_w = 80;
    if (target_w > 640) target_w = 640;
    if (quality < 8) quality = 8;
    if (quality > 90) quality = 90;

    if (ensure_live_snap() != 0) return NULL;

    int rot = eff_rotation();
    int portrait = (rot == 90 || rot == 270);
    int dw = (target_w + 15) & ~15;
    int dh = portrait ? (((dw * 16 / 9) + 15) & ~15) : (((dw * 9 / 16) + 15) & ~15);
    if (dh > 960) dh = 960;

    uint8_t qlum[64], qchr[64];
    float inv_ql[64], inv_qc[64];
    int scale = quality < 50 ? (5000 / quality) : (200 - quality * 2);
    for (int r = 0; r < 8; r++) {
        for (int c = 0; c < 8; c++) {
            int i = r * 8 + c;
            int vl = (kStdQLum[i] * scale + 50) / 100;
            int vc = (kStdQChr[i] * scale + 50) / 100;
            if (vl < 1) vl = 1; else if (vl > 255) vl = 255;
            if (vc < 1) vc = 1; else if (vc > 255) vc = 255;
            qlum[i] = (uint8_t)vl; qchr[i] = (uint8_t)vc;
            float aan_f = 1.0f / (8.0f * kAanScale[r] * kAanScale[c]);
            inv_ql[i] = aan_f / (float)vl;
            inv_qc[i] = aan_f / (float)vc;
        }
    }

    size_t cap = (size_t)dw * (size_t)dh + 8192;
    uint8_t *jbuf = (uint8_t *)malloc(cap);
    if (!jbuf) return NULL;
    JpgOut o;
    o.buf = jbuf; o.pos = 0; o.cap = cap; o.bitbuf = 0; o.bitcnt = 0;

    /* SOI + APP0 JFIF */
    jo_byte(&o, 0xff); jo_byte(&o, 0xd8);
    static const uint8_t app0[18] = {0xff,0xe0,0,16,'J','F','I','F',0,1,1,0,0,1,0,1,0,0};
    for (int i = 0; i < 18; i++) jo_byte(&o, app0[i]);
    jo_byte(&o, 0xff); jo_byte(&o, 0xdb); jo_u16be(&o, 67); jo_byte(&o, 0);
    for (int i = 0; i < 64; i++) jo_byte(&o, qlum[kZigzag[i]]);
    jo_byte(&o, 0xff); jo_byte(&o, 0xdb); jo_u16be(&o, 67); jo_byte(&o, 1);
    for (int i = 0; i < 64; i++) jo_byte(&o, qchr[kZigzag[i]]);
    jo_byte(&o, 0xff); jo_byte(&o, 0xc0); jo_u16be(&o, 17);
    jo_byte(&o, 8); jo_u16be(&o, (uint16_t)dh); jo_u16be(&o, (uint16_t)dw);
    jo_byte(&o, 3);
    jo_byte(&o, 1); jo_byte(&o, 0x22); jo_byte(&o, 0);
    jo_byte(&o, 2); jo_byte(&o, 0x11); jo_byte(&o, 1);
    jo_byte(&o, 3); jo_byte(&o, 0x11); jo_byte(&o, 1);
    jo_dht(&o, 0x00, kBitsDCLum, kValDCLum, 12);
    jo_dht(&o, 0x10, kBitsACLum, kValACLum, 162);
    jo_dht(&o, 0x01, kBitsDCChr, kValDCChr, 12);
    jo_dht(&o, 0x11, kBitsACChr, kValACChr, 162);
    jo_byte(&o, 0xff); jo_byte(&o, 0xda); jo_u16be(&o, 12);
    jo_byte(&o, 3);
    jo_byte(&o, 1); jo_byte(&o, 0x00);
    jo_byte(&o, 2); jo_byte(&o, 0x11);
    jo_byte(&o, 3); jo_byte(&o, 0x11);
    jo_byte(&o, 0); jo_byte(&o, 63); jo_byte(&o, 0);

    pthread_mutex_lock(&g_win.snap_mu);
    int sw = g_win.snap_w, sh = g_win.snap_h, st = g_win.snap_stride;
    int cst = (st / 2 + 15) & ~15;
    const uint8_t *Y = g_win.snap_yuv;
    const uint8_t *V = Y + (size_t)st * (size_t)sh;
    const uint8_t *U = V + (size_t)cst * (size_t)(sh / 2);

    int prev_y = 0, prev_cb = 0, prev_cr = 0;
    float by[4][64], bcb[64], bcr[64];
    for (int my = 0; my < dh; my += 16) {
        for (int mx = 0; mx < dw; mx += 16) {
            for (int r = 0; r < 16; r++) {
                int by_idx = (r >= 8) ? 2 : 0;
                int ry = r & 7;
                for (int c = 0; c < 16; c++) {
                    uint8_t yv, uv, vv;
                    sample_rot_yuv(Y, U, V, sw, sh, st, cst, mx + c, my + r, dw, dh, rot, &yv, &uv, &vv);
                    int bi = by_idx + (c >= 8 ? 1 : 0);
                    by[bi][ry * 8 + (c & 7)] = (float)yv - 128.0f;
                    if ((r & 1) == 0 && (c & 1) == 0) {
                        int ci = (r >> 1) * 8 + (c >> 1);
                        bcb[ci] = (float)uv - 128.0f;
                        bcr[ci] = (float)vv - 128.0f;
                    }
                }
            }
            encode_block_aan(&o, by[0], inv_ql, &prev_y, &g_hdcl, &g_hacl);
            encode_block_aan(&o, by[1], inv_ql, &prev_y, &g_hdcl, &g_hacl);
            encode_block_aan(&o, by[2], inv_ql, &prev_y, &g_hdcl, &g_hacl);
            encode_block_aan(&o, by[3], inv_ql, &prev_y, &g_hdcl, &g_hacl);
            encode_block_aan(&o, bcb,   inv_qc, &prev_cb, &g_hdcc, &g_hacc);
            encode_block_aan(&o, bcr,   inv_qc, &prev_cr, &g_hdcc, &g_hacc);
        }
    }
    pthread_mutex_unlock(&g_win.snap_mu);

    jo_flushbits(&o);
    jo_byte(&o, 0xff); jo_byte(&o, 0xd9);
    if (out_w) *out_w = dw;
    if (out_h) *out_h = dh;
    if (out_bytes) *out_bytes = (int)o.pos;
    return jbuf;
}

static int write_preview_jpg(int target_w, int quality, int *out_w, int *out_h, int *out_bytes) {
    int ow = 0, oh = 0, ob = 0;
    uint8_t *jbuf = encode_preview_jpg_mem(target_w, quality, &ow, &oh, &ob);
    if (!jbuf) return -1;
    int fd = open(PREVIEW_JPG ".tmp", O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        write_all(fd, jbuf, (size_t)ob);
        close(fd);
        chmod(PREVIEW_JPG ".tmp", 0666);
        rename(PREVIEW_JPG ".tmp", PREVIEW_JPG);
    }
    free(jbuf);
    if (out_w) *out_w = ow;
    if (out_h) *out_h = oh;
    if (out_bytes) *out_bytes = ob;
    return 0;
}

/* --- Live Exposure Light Meter (Matrix + Center-Weighted + 8% Spot) + 16-Bin Histogram --- */
static void cmd_meter(char *resp, size_t rsz) {
    if (!g_d.cam_open) {
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"camera_sleeping\"}\n");
        return;
    }
    if (ensure_live_snap() != 0) {
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"no_frame\"}\n");
        return;
    }
    uint32_t bins[16];
    memset(bins, 0, sizeof(bins));
    uint64_t m_sum = 0, c_sum = 0, c_wt = 0, s_sum = 0;
    uint32_t total = 0, s_cnt = 0, hi = 0, lo = 0;

    pthread_mutex_lock(&g_win.snap_mu);
    int sw = g_win.snap_w, sh = g_win.snap_h, st = g_win.snap_stride;
    const uint8_t *Y = g_win.snap_yuv;
    int cx0 = sw / 4, cx1 = (sw * 3) / 4;
    int cy0 = sh / 4, cy1 = (sh * 3) / 4;
    /* Spot metering zone: tight center ~10% area (middle 28% x 28% box) */
    int sx0 = (sw * 36) / 100, sx1 = (sw * 64) / 100;
    int sy0 = (sh * 36) / 100, sy1 = (sh * 64) / 100;
    for (int y = 0; y < sh; y += 4) {
        const uint8_t *row = Y + (size_t)y * (size_t)st;
        int in_cy = (y >= cy0 && y < cy1);
        int in_sy = (y >= sy0 && y < sy1);
        for (int x = 0; x < sw; x += 4) {
            uint8_t v = row[x];
            bins[v >> 4]++;
            total++;
            m_sum += v;
            if (v >= 245) hi++;
            else if (v <= 12) lo++;
            uint32_t wt = (in_cy && x >= cx0 && x < cx1) ? 3u : 1u;
            c_sum += (uint64_t)v * wt;
            c_wt += wt;
            if (in_sy && x >= sx0 && x < sx1) {
                s_sum += v;
                s_cnt++;
            }
        }
    }
    pthread_mutex_unlock(&g_win.snap_mu);

    float y_matrix = total ? ((float)m_sum / (float)total) : 118.0f;
    float y_center = c_wt  ? ((float)c_sum / (float)c_wt)  : 118.0f;
    float y_spot   = s_cnt ? ((float)s_sum / (float)s_cnt) : y_center;
    float ev_diff  = log2f((y_center < 2.0f ? 2.0f : y_center) / 118.0f);
    if (ev_diff < -3.5f) ev_diff = -3.5f;
    if (ev_diff > 3.5f) ev_diff = 3.5f;
    float clip_hi = total ? (100.0f * (float)hi / (float)total) : 0.0f;
    float clip_lo = total ? (100.0f * (float)lo / (float)total) : 0.0f;

    uint32_t bmax = 1;
    for (int i = 0; i < 16; i++) if (bins[i] > bmax) bmax = bins[i];
    int nh[16];
    for (int i = 0; i < 16; i++) nh[i] = (int)((bins[i] * 100u) / bmax);

    const char *zone = "曝光准确";
    if (ev_diff >= 1.3f || clip_hi >= 15.0f) zone = "明显过曝";
    else if (ev_diff >= 0.55f) zone = "画面偏亮";
    else if (ev_diff <= -1.3f || clip_lo >= 25.0f) zone = "明显欠曝";
    else if (ev_diff <= -0.55f) zone = "画面偏暗";

    snprintf(resp, rsz,
        "{\"ok\":true,\"avg_y\":%.1f,\"y_matrix\":%.1f,\"y_center\":%.1f,\"y_spot\":%.1f,"
        "\"ev_diff\":%.2f,\"clip_hi\":%.1f,\"clip_lo\":%.1f,"
        "\"iso\":\"%s\",\"ev\":%d,\"flash\":\"%s\",\"wb\":\"%s\",\"zone\":\"%s\","
        "\"hist\":[%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d]}\n",
        y_center, y_matrix, y_center, y_spot, ev_diff, clip_hi, clip_lo,
        g_d.iso, g_d.ev, g_d.flash, g_d.wb, zone,
        nh[0],nh[1],nh[2],nh[3],nh[4],nh[5],nh[6],nh[7],
        nh[8],nh[9],nh[10],nh[11],nh[12],nh[13],nh[14],nh[15]);
}

static int write_preview_images(void) {
    g_win.snap_ready = 0;
    g_win.want_preview_snap = 1;
    for (int i = 0; i < 30 && !g_win.snap_ready; i++) usleep(25000);
    g_win.want_preview_snap = 0;
    if (!g_win.snap_ready) return -1;

    pthread_mutex_lock(&g_win.snap_mu);
    int sw = g_win.snap_w, sh = g_win.snap_h, st = g_win.snap_stride;
    int rot = eff_rotation();
    int portrait = (rot == 90 || rot == 270);
    int ow = portrait ? (sh / 2) : (sw / 2); /* 360x640 upright or 640x360 */
    int oh = portrait ? (sw / 2) : (sh / 2);
    size_t y_plane = (size_t)st * (size_t)sh;
    int c_stride = (st / 2 + 15) & ~15;
    size_t v_plane = (size_t)c_stride * (size_t)(sh / 2);
    const uint8_t *Y = g_win.snap_yuv;
    const uint8_t *V = Y + y_plane;
    const uint8_t *U = V + v_plane;

    size_t rgb_sz = (size_t)ow * (size_t)oh * 3;
    uint8_t *ppm_rgb = (uint8_t *)malloc(rgb_sz);
    uint8_t *bmp_bgr = (uint8_t *)malloc(rgb_sz);
    if (!ppm_rgb || !bmp_bgr) {
        if (ppm_rgb) free(ppm_rgb);
        if (bmp_bgr) free(bmp_bgr);
        pthread_mutex_unlock(&g_win.snap_mu);
        return -2;
    }

    for (int y = 0; y < oh; y++) {
        uint8_t *dst_p = ppm_rgb + (size_t)y * (size_t)ow * 3;
        uint8_t *dst_b = bmp_bgr + (size_t)(oh - 1 - y) * (size_t)ow * 3;
        for (int x = 0; x < ow; x++) {
            uint8_t y0, u0, v0;
            sample_rot_yuv(Y, U, V, sw, sh, st, c_stride, x, y, ow, oh, rot, &y0, &u0, &v0);
            int yv = (int)y0 - 16;
            int u  = (int)u0 - 128;
            int v  = (int)v0 - 128;
            int c  = 298 * yv;
            uint8_t r = clamp8((c + 409 * v + 128) >> 8);
            uint8_t g = clamp8((c - 100 * u - 208 * v + 128) >> 8);
            uint8_t b = clamp8((c + 516 * u + 128) >> 8);
            dst_p[0] = r; dst_p[1] = g; dst_p[2] = b; dst_p += 3;
            dst_b[0] = b; dst_b[1] = g; dst_b[2] = r; dst_b += 3;
        }
    }
    pthread_mutex_unlock(&g_win.snap_mu);

    /* Write atomic BMP (for Web browser) */
    uint8_t bhdr[54];
    memset(bhdr, 0, sizeof(bhdr));
    bhdr[0] = 'B'; bhdr[1] = 'M';
    put_u32(bhdr + 2, 54 + (uint32_t)rgb_sz);
    put_u32(bhdr + 10, 54);
    put_u32(bhdr + 14, 40);
    put_i32(bhdr + 18, ow);
    put_i32(bhdr + 22, oh);
    put_u16(bhdr + 26, 1);
    put_u16(bhdr + 28, 24);
    put_u32(bhdr + 34, (uint32_t)rgb_sz);

    int fd = open(PREVIEW_BMP ".tmp", O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        write_all(fd, bhdr, 54);
        write_all(fd, bmp_bgr, rgb_sz);
        close(fd);
        chmod(PREVIEW_BMP ".tmp", 0666);
        /* Rename via libc? Avoid extra extern: just write directly */
    }
    fd = open(PREVIEW_BMP, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        write_all(fd, bhdr, 54);
        write_all(fd, bmp_bgr, rgb_sz);
        close(fd);
        chmod(PREVIEW_BMP, 0666);
    }
    unlink(PREVIEW_BMP ".tmp");

    /* Write PPM P6 (for Tkinter native PhotoImage) */
    char phdr[64];
    int plen = snprintf(phdr, sizeof(phdr), "P6\n%d %d\n255\n", ow, oh);
    fd = open(PREVIEW_PPM, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        write_all(fd, phdr, (size_t)plen);
        write_all(fd, ppm_rgb, rgb_sz);
        close(fd);
        chmod(PREVIEW_PPM, 0666);
    }

    free(ppm_rgb);
    free(bmp_bgr);
    return 0;
}

/* --- Camera HAL Memory (mmap ION fd when fd >= 0!) --- */
typedef struct {
    camera_memory_t base;
    int is_mmap;
} MyCamMem;

static void mem_release(camera_memory_t *m) {
    if (!m) return;
    /* MTK HAL copies camera_memory_t by value into C++ objects and passes &copy to release()!
     * Always recover our heap allocation via m->handle, NEVER cast m directly! */
    MyCamMem *mm = (MyCamMem *)m->handle;
    if (!mm) return;
    m->handle = NULL;
    if (mm->base.data) {
        if (mm->is_mmap) munmap(mm->base.data, mm->base.size);
        else free(mm->base.data);
        mm->base.data = NULL;
    }
    free(mm);
}

static camera_memory_t *my_get_memory(int fd, size_t buf_size, unsigned int num_bufs, void *user) {
    (void)user;
    MyCamMem *mm = (MyCamMem *)malloc(sizeof(MyCamMem));
    if (!mm) return NULL;
    memset(mm, 0, sizeof(*mm));
    size_t total = buf_size * (num_bufs ? num_bufs : 1);
    if (fd >= 0) {
        void *p = mmap(NULL, total, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (p != MAP_FAILED) { mm->base.data = p; mm->is_mmap = 1; }
    }
    if (!mm->base.data) { mm->base.data = malloc(total); mm->is_mmap = 0; }
    mm->base.size = total;
    mm->base.handle = mm;
    mm->base.release = mem_release;
    return &mm->base;
}

/* --- Video & Audio Encoder Drain --- */
static void try_start_muxer_locked(void) {
    if (g_d.mux_started || !g_d.mux) return;
    if (g_d.vtrack >= 0 && (!g_d.want_audio_track || g_d.atrack >= 0)) {
        int rc = p_AMediaMuxer_start(g_d.mux);
        printf("[mux] start vtrack=%d atrack=%d want_a=%d -> rc=%d\n",
               (int)g_d.vtrack, (int)g_d.atrack, g_d.want_audio_track, rc);
        fflush(NULL);
        if (rc == 0) g_d.mux_started = 1;
    }
}

static void drain_venc(int wait_eos) {
    if (!g_d.venc) return;
    AMediaCodecBufferInfo info;
    for (int loops = 0; loops < (wait_eos ? 60 : 12); loops++) {
        ssize_t oidx = p_AMediaCodec_dequeueOutputBuffer(g_d.venc, &info, wait_eos ? 15000 : 0);
        if (oidx == -2) {
            AMediaFormat *ofmt = p_AMediaCodec_getOutputFormat(g_d.venc);
            pthread_mutex_lock(&g_d.mux_mu);
            if (g_d.mux && g_d.vtrack < 0) {
                ssize_t idx = p_AMediaMuxer_addTrack(g_d.mux, ofmt);
                /* Android 7.0 NdkMediaMuxer bug: track index 1 is passed to translate_error() -> -10000! */
                if (idx == -10000 && g_d.atrack == 0) idx = 1;
                g_d.vtrack = idx;
                printf("[mux] addVideoTrack -> %d\n", (int)g_d.vtrack); fflush(NULL);
                try_start_muxer_locked();
            }
            pthread_mutex_unlock(&g_d.mux_mu);
            p_AMediaFormat_delete(ofmt);
        } else if (oidx >= 0) {
            size_t bsz = 0;
            uint8_t *obuf = p_AMediaCodec_getOutputBuffer(g_d.venc, (size_t)oidx, &bsz);
            if (obuf && info.size > 0 && !(info.flags & 2)) {
                pthread_mutex_lock(&g_d.mux_mu);
                if (g_d.mux_started && g_d.vtrack >= 0) {
                    p_AMediaMuxer_writeSampleData(g_d.mux, (size_t)g_d.vtrack, obuf, &info);
                    g_d.enc_vpkts++;
                }
                pthread_mutex_unlock(&g_d.mux_mu);
            }
            p_AMediaCodec_releaseOutputBuffer(g_d.venc, (size_t)oidx, 0);
            if (info.flags & 4) break;
        } else if (oidx == -1) {
            if (!wait_eos) break;
        } else if (oidx == -3) {
            continue;
        } else {
            break;
        }
    }
}

static void drain_aenc(int wait_eos) {
    if (!g_d.aenc) return;
    AMediaCodecBufferInfo info;
    for (int loops = 0; loops < (wait_eos ? 40 : 8); loops++) {
        ssize_t oidx = p_AMediaCodec_dequeueOutputBuffer(g_d.aenc, &info, wait_eos ? 10000 : 0);
        if (oidx == -2) {
            AMediaFormat *ofmt = p_AMediaCodec_getOutputFormat(g_d.aenc);
            pthread_mutex_lock(&g_d.mux_mu);
            if (g_d.mux && g_d.atrack < 0) {
                ssize_t idx = p_AMediaMuxer_addTrack(g_d.mux, ofmt);
                if (idx == -10000 && g_d.vtrack == 0) idx = 1;
                g_d.atrack = idx;
                printf("[mux] addAudioTrack -> %d\n", (int)g_d.atrack); fflush(NULL);
                try_start_muxer_locked();
            }
            pthread_mutex_unlock(&g_d.mux_mu);
            p_AMediaFormat_delete(ofmt);
        } else if (oidx >= 0) {
            size_t bsz = 0;
            uint8_t *obuf = p_AMediaCodec_getOutputBuffer(g_d.aenc, (size_t)oidx, &bsz);
            if (obuf && info.size > 0 && !(info.flags & 2)) {
                pthread_mutex_lock(&g_d.mux_mu);
                if (g_d.mux_started && g_d.atrack >= 0) {
                    p_AMediaMuxer_writeSampleData(g_d.mux, (size_t)g_d.atrack, obuf, &info);
                    g_d.enc_apkts++;
                }
                pthread_mutex_unlock(&g_d.mux_mu);
            }
            p_AMediaCodec_releaseOutputBuffer(g_d.aenc, (size_t)oidx, 0);
            if (info.flags & 4) break;
        } else if (oidx == -1) {
            if (!wait_eos) break;
        } else if (oidx == -3) {
            continue;
        } else {
            break;
        }
    }
}

static void *audio_capture_thread(void *arg) {
    (void)arg;
    const size_t chunk = (size_t)(g_d.audio_ch ? g_d.audio_ch : 2) * 2048; /* 1024 frames S16_LE @ 48kHz */
    uint8_t *buf = (uint8_t *)malloc(chunk);
    if (!buf) return NULL;
    int64_t t0 = mono_us();
    uint64_t last_pts = 0;
    /* 1st-order ~30Hz DC-blocking HPF per channel (removes MT6328 DCCMODE DC bias) + +12dB clean gain */
    float hp_x[2] = {0.0f, 0.0f}, hp_y[2] = {0.0f, 0.0f};
    int ch_cnt = g_d.audio_ch ? g_d.audio_ch : 2;
    if (ch_cnt > 2) ch_cnt = 2;
    while (!g_d.audio_stop) {
        if (p_pcm_read(g_d.pcm, buf, (unsigned int)chunk) != 0) {
            usleep(10000);
            continue;
        }
        int16_t *sp = (int16_t *)buf;
        size_t nsamp = chunk / 2;
        for (size_t i = 0; i < nsamp; i++) {
            int c = (ch_cnt == 2) ? (int)(i & 1) : 0;
            float x = (float)sp[i];
            float y = x - hp_x[c] + 0.996f * hp_y[c];
            hp_x[c] = x;
            hp_y[c] = y;
            float out = y * 4.0f;
            if (out > 32767.0f) out = 32767.0f;
            else if (out < -32768.0f) out = -32768.0f;
            sp[i] = (int16_t)out;
        }
        uint64_t pts = (uint64_t)(mono_us() - t0);
        if (pts <= last_pts) pts = last_pts + 21333;
        last_pts = pts;
        ssize_t iidx = p_AMediaCodec_dequeueInputBuffer(g_d.aenc, 10000);
        if (iidx >= 0) {
            size_t isz = 0;
            uint8_t *ibuf = p_AMediaCodec_getInputBuffer(g_d.aenc, (size_t)iidx, &isz);
            if (ibuf && isz >= chunk) {
                memcpy(ibuf, buf, chunk);
                p_AMediaCodec_queueInputBuffer(g_d.aenc, (size_t)iidx, 0, chunk, pts, 0);
            }
        }
        drain_aenc(0);
    }
    ssize_t iidx = p_AMediaCodec_dequeueInputBuffer(g_d.aenc, 20000);
    if (iidx >= 0) p_AMediaCodec_queueInputBuffer(g_d.aenc, (size_t)iidx, 0, 0, last_pts + 21333, 4);
    drain_aenc(1);
    free(buf);
    return NULL;
}

/* --- Camera HAL Callbacks --- */
static void my_notify_cb(int32_t msg_type, int32_t ext1, int32_t ext2, void *user) {
    (void)ext1; (void)ext2; (void)user;
    if (msg_type == 0x04 /* CAMERA_MSG_FOCUS */) {
        g_d.got_focus = 1;
    }
}

static void save_jpeg_bytes(const uint8_t *p, size_t len) {
    if (!g_d.pending_jpg_path[0] || len < 1000) return;
    int fd = open(g_d.pending_jpg_path, O_WRONLY | O_CREAT | O_TRUNC, 0664);
    if (fd >= 0) {
        write_all(fd, p, len);
        fsync(fd);
        close(fd);
        chmod(g_d.pending_jpg_path, 0664);
        g_d.last_jpg_bytes = (uint32_t)len;
        g_d.got_jpeg = 1;
    }
}

static void my_data_cb(int32_t msg_type, const camera_memory_t *data, unsigned int index, void *meta, void *user) {
    (void)index; (void)meta; (void)user;
    if (!data || !data->data || data->size < 1000) return;
    if (msg_type == 0x100) {
        save_jpeg_bytes((const uint8_t *)data->data, data->size);
    } else if (msg_type == 0x20000000) {
        const uint8_t *p = (const uint8_t *)data->data;
        for (size_t off = 0; off < 64 && off + 3 < data->size; off++) {
            if (p[off] == 0xff && p[off + 1] == 0xd8 && p[off + 2] == 0xff) {
                save_jpeg_bytes(p + off, data->size - off);
                break;
            }
        }
    }
}

static void my_data_ts_cb(int64_t ts_ns, int32_t msg_type, const camera_memory_t *data, unsigned int index, void *user) {
    (void)user;
    if (msg_type == 0x020 && data && data->data) {
        size_t y_sz = (size_t)g_d.vid_w * (size_t)g_d.vid_h;
        size_t uv_sz = y_sz / 4;
        size_t one_yuv = y_sz + uv_sz * 2;
        const uint8_t *src = (const uint8_t *)data->data;
        if (data->size >= one_yuv * (index + 1) && index > 0) src += one_yuv * index;
        if (g_d.recording && g_d.venc) {
            if (!g_d.first_vts_ns) g_d.first_vts_ns = ts_ns;
            uint64_t pts_us = (uint64_t)((ts_ns - g_d.first_vts_ns) / 1000LL);
            ssize_t iidx = p_AMediaCodec_dequeueInputBuffer(g_d.venc, 5000);
            if (iidx >= 0) {
                size_t isz = 0;
                uint8_t *ibuf = p_AMediaCodec_getInputBuffer(g_d.venc, (size_t)iidx, &isz);
                if (ibuf && isz >= one_yuv) {
                    /* YV12 (Y,V,U) -> I420 (Y,U,V) */
                    memcpy(ibuf, src, y_sz);
                    memcpy(ibuf + y_sz, src + y_sz + uv_sz, uv_sz);
                    memcpy(ibuf + y_sz + uv_sz, src + y_sz, uv_sz);
                    p_AMediaCodec_queueInputBuffer(g_d.venc, (size_t)iidx, 0, one_yuv, pts_us, 0);
                }
            }
            drain_venc(0);
            g_d.vid_frames++;
        }
        if (g_d.cdev) g_d.cdev->ops->release_recording_frame(g_d.cdev, src);
    }
}

/* --- Camera Open / Configure / Close --- */
static int apply_camera_params(int for_video, const char *raw_prefix) {
    if (!g_d.cam_open || !g_d.cdev) return -1;
    char *orig = g_d.cdev->ops->get_parameters(g_d.cdev);
    if (!orig) return -2;
    size_t sz = strlen(orig) + 1024;
    char *buf = (char *)malloc(sz);
    if (!buf) { g_d.cdev->ops->put_parameters(g_d.cdev, orig); return -3; }

    const char *tone = (for_video && g_d.flat_profile) ? "low" : "middle";
    const char *fmode = for_video ? "continuous-video" : "continuous-picture";
    /* CRITICAL MTK HAL1 rule: ZSD grabs a buffered pre-flash frame before flash fires!
     * Disable ZSD whenever flash is on/auto so MTK runs synchronized pre-flash AE/AWB metering! */
    int flash_active = (strcmp(g_d.flash, "on") == 0 || strcmp(g_d.flash, "auto") == 0);
    const char *zsd = (g_d.eng_mode || for_video || flash_active) ? "off" : "on";
    int erot = eff_rotation();

    if (g_d.eng_mode && raw_prefix && raw_prefix[0]) {
        snprintf(buf, sz,
            "%s;picture-size=%dx%d;preview-size=1280x720;video-size=%dx%d;"
            "jpeg-quality=96;rotation=%d;zsd-mode=off;recording-hint=false;"
            "focus-mode=%s;3dnr-mode=on;iso-speed=%s;exposure-compensation=%d;"
            "whitebalance=%s;flash-mode=%s;contrast=%s;saturation=%s;edge=%s;"
            "rawsave-mode=2;isp-mode=1;rawfname=%s",
            orig, g_d.pic_w, g_d.pic_h, g_d.vid_w, g_d.vid_h,
            erot, fmode, g_d.iso, g_d.ev, g_d.wb, g_d.flash,
            tone, tone, tone, raw_prefix);
    } else {
        snprintf(buf, sz,
            "%s;picture-size=%dx%d;preview-size=1280x720;video-size=%dx%d;"
            "jpeg-quality=96;rotation=%d;zsd-mode=%s;recording-hint=%s;"
            "focus-mode=%s;3dnr-mode=on;video-stabilization=%s;"
            "iso-speed=%s;exposure-compensation=%d;whitebalance=%s;flash-mode=%s;"
            "contrast=%s;saturation=%s;edge=%s",
            orig, g_d.pic_w, g_d.pic_h, g_d.vid_w, g_d.vid_h,
            erot, zsd, for_video ? "true" : "false",
            fmode, for_video ? "true" : "false",
            g_d.iso, g_d.ev, g_d.wb, g_d.flash,
            tone, tone, tone);
    }
    g_d.cdev->ops->put_parameters(g_d.cdev, orig);
    int rc = g_d.cdev->ops->set_parameters(g_d.cdev, buf);
    free(buf);
    g_d.last_for_video = for_video;
    g_d.params_dirty = 0;
    return rc;
}

static void camera_close(void) {
    if (!g_d.cam_open) return;
    if (g_d.cdev) {
        if (g_d.preview_on) {
            g_d.cdev->ops->stop_preview(g_d.cdev);
            g_d.preview_on = 0;
        }
        g_d.cdev->ops->set_preview_window(g_d.cdev, NULL);
        g_d.cdev->ops->release(g_d.cdev);
        g_d.hdev->close(g_d.hdev);
        g_d.cdev = NULL;
        g_d.hdev = NULL;
    }
    win_free(&g_win);
    g_d.cam_open = 0;
    g_d.eng_mode = 0;
}

static int camera_open(int want_eng, int for_video, const char *raw_prefix) {
    if (g_d.cam_open && g_d.eng_mode == want_eng) {
        if (g_d.params_dirty || g_d.last_for_video != for_video || (want_eng && raw_prefix && raw_prefix[0])) {
            apply_camera_params(for_video, raw_prefix);
        }
        if (!g_d.preview_on) {
            g_d.cdev->ops->start_preview(g_d.cdev);
            g_d.preview_on = 1;
        }
        return 0;
    }
    if (g_d.cam_open) camera_close();

    if (p_property_set) {
        p_property_set("mtk.client.appmode", want_eng ? "MtkEng" : "Default");
    }
    int n = g_d.cmod->get_number_of_cameras();
    if (n <= 0) return -10;
    hw_device_t *hdev = NULL;
    int rc = g_d.cmod->open_legacy(g_d.hmod, "0", 0x100, &hdev);
    if (rc != 0 || !hdev) return -11;

    g_d.hdev = hdev;
    g_d.cdev = (camera_device_t *)hdev;
    g_d.cam_open = 1;
    g_d.eng_mode = want_eng;

    g_d.cdev->ops->set_callbacks(g_d.cdev, my_notify_cb, my_data_cb, my_data_ts_cb, my_get_memory, NULL);
    g_d.cdev->ops->enable_msg_type(g_d.cdev, 0x1a7); /* ERROR|SHUTTER|FOCUS|VIDEO|RAW|COMPRESSED */

    apply_camera_params(for_video, raw_prefix);
    g_win.frames = 0;
    rc = g_d.cdev->ops->set_preview_window(g_d.cdev, &g_win.ops);
    if (rc != 0) { camera_close(); return -12; }
    rc = g_d.cdev->ops->start_preview(g_d.cdev);
    if (rc != 0) { camera_close(); return -13; }
    g_d.preview_on = 1;

    /* Wait ~0.6s for 3A (AE/AWB/AF) warmup on fresh open */
    for (int i = 0; i < 15 && g_win.frames < 10; i++) usleep(60000);
    return 0;
}

/* --- External SD auto-detection ("有SD卡就录卡，没有就录本机") --- */
static int is_extsd_mounted(void) {
    b_stat_t st_m, st_p;
    memset(&st_m, 0, sizeof(st_m));
    memset(&st_p, 0, sizeof(st_p));
    if (stat(EXTSD_MOUNT, &st_m) != 0 || stat(EXTSD_PARENT, &st_p) != 0) return 0;
    if (st_m.st_dev == st_p.st_dev) return 0; /* not a separate mounted filesystem */
    if (access(EXTSD_MOUNT, 2 /* W_OK */) != 0) return 0;
    return 1;
}

static void resolve_dcim_dir(char *real_dir, size_t rsz, char *pub_dir, size_t psz, const char **tag_out) {
    if (strcmp(g_d.storage_mode, "internal") != 0 && is_extsd_mounted()) {
        mkdir("/data/debian/mnt/extsd/DCIM", 0775);
        mkdir(EXTSD_DCIM, 0775);
        if (access(EXTSD_DCIM, 2 /* W_OK */) == 0) {
            snprintf(real_dir, rsz, "%s", EXTSD_DCIM);
            snprintf(pub_dir, psz, "%s", EXTSD_PUBLIC);
            if (tag_out) *tag_out = "extsd";
            return;
        }
    }
    mkdir("/data/media/0/DCIM", 0775);
    mkdir(DCIM_DIR, 0775);
    snprintf(real_dir, rsz, "%s", DCIM_DIR);
    snprintf(pub_dir, psz, "%s", DCIM_PUBLIC);
    if (tag_out) *tag_out = "internal";
}

/* --- Find MTK dumped raw file matching token (MTK inserts pure__WxH_10_1 before '.') --- */
static int find_raw_file(const char *dir_path, const char *token, char *out_path, size_t out_sz) {
    void *dp = opendir(dir_path);
    if (!dp) return -1;
    b_dirent_t *de;
    int found = 0;
    while ((de = readdir(dp)) != NULL) {
        if (strstr(de->d_name, token) != NULL && !strstr(de->d_name, ".dng") && !strstr(de->d_name, ".jpg")) {
            snprintf(out_path, out_sz, "%s/%s", dir_path, de->d_name);
            found = 1;
            break;
        }
    }
    closedir(dp);
    return found ? 0 : -1;
}

/* --- Command: PHOTO --- */
static void cmd_photo(int want_raw, char *resp, size_t rsz) {
    if (g_d.recording) {
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"recording_active\"}\n");
        return;
    }
    g_d.capturing = 1;
    int64_t t0 = mono_ms();
    char ts[32];
    make_timestamp(ts, sizeof(ts));

    char save_real[160], save_pub[160];
    const char *stag = "internal";
    resolve_dcim_dir(save_real, sizeof(save_real), save_pub, sizeof(save_pub), &stag);

    char raw_base[64];
    char raw_prefix[256];
    raw_base[0] = 0; raw_prefix[0] = 0;
    if (want_raw) {
        snprintf(raw_base, sizeof(raw_base), "rawtmp_%s", ts);
        snprintf(raw_prefix, sizeof(raw_prefix), "%s/%s", save_real, raw_base);
    }

    int rc = camera_open(want_raw ? 1 : 0, 0, want_raw ? raw_prefix : NULL);
    if (rc != 0) {
        g_d.capturing = 0;
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"camera_open_failed\",\"rc\":%d}\n", rc);
        return;
    }
    /* Ensure preview is running (take_picture stops preview on non-ZSD) */
    if (!g_d.preview_on) {
        g_d.cdev->ops->start_preview(g_d.cdev);
        g_d.preview_on = 1;
        usleep(300000);
    }

    snprintf(g_d.pending_jpg_path, sizeof(g_d.pending_jpg_path), "%s/IMG_%s.jpg", save_real, ts);
    g_d.got_jpeg = 0;
    g_d.last_jpg_bytes = 0;

    /* Trigger MTK 3A pre-flash AE/AWB metering & AF lock before shutter when flash is on/auto! */
    int did_af = 0;
    if (strcmp(g_d.flash, "on") == 0 || strcmp(g_d.flash, "auto") == 0) {
        g_d.got_focus = 0;
        if (g_d.cdev->ops->auto_focus) {
            g_d.cdev->ops->auto_focus(g_d.cdev);
            did_af = 1;
            for (int i = 0; i < 40 && !g_d.got_focus; i++) usleep(50000);
        }
    }

    rc = g_d.cdev->ops->take_picture(g_d.cdev);
    if (rc != 0) {
        if (did_af && g_d.cdev->ops->cancel_auto_focus) g_d.cdev->ops->cancel_auto_focus(g_d.cdev);
        g_d.capturing = 0;
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"take_picture_failed\",\"rc\":%d}\n", rc);
        return;
    }
    for (int i = 0; i < 80 && !g_d.got_jpeg; i++) usleep(100000);
    /* Give MTK Capture@CmdQue thread ~250ms to finish releasing Shot resources cleanly */
    usleep(250000);
    if (did_af && g_d.cdev->ops->cancel_auto_focus) g_d.cdev->ops->cancel_auto_focus(g_d.cdev);

    /* Non-ZSD / MtkEng stops preview after capture -> restart so next shot is instant! */
    if (!g_d.cdev->ops->preview_enabled(g_d.cdev)) {
        g_d.cdev->ops->start_preview(g_d.cdev);
        g_d.preview_on = 1;
        usleep(150000);
    }

    if (!g_d.got_jpeg) {
        g_d.capturing = 0;
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"capture_timeout\"}\n");
        return;
    }

    snprintf(g_d.last_file, sizeof(g_d.last_file), "%s/IMG_%s.jpg", save_pub, ts);
    g_d.last_dng[0] = 0;
    uint32_t dng_bytes = 0;

    if (want_raw) {
        char dumped_raw[320];
        if (find_raw_file(save_real, raw_base, dumped_raw, sizeof(dumped_raw)) == 0) {
            char dng_real[256];
            snprintf(dng_real, sizeof(dng_real), "%s/IMG_%s.dng", save_real, ts);
            int drc = write_dng_from_raw16(dumped_raw, dng_real, 4208, 3120, eff_rotation());
            unlink(dumped_raw);
            if (drc == 0) {
                b_stat_t st;
                memset(&st, 0, sizeof(st));
                if (stat(dng_real, &st) == 0) dng_bytes = (uint32_t)st.st_size;
                snprintf(g_d.last_dng, sizeof(g_d.last_dng), "%s/IMG_%s.dng", save_pub, ts);
            }
        }
    }

    int elapsed = (int)(mono_ms() - t0);
    g_d.capturing = 0;
    if (g_d.last_dng[0]) {
        snprintf(resp, rsz,
            "{\"ok\":true,\"file\":\"%s\",\"bytes\":%u,\"dng\":\"%s\",\"dng_bytes\":%u,\"storage\":\"%s\",\"ms\":%d}\n",
            g_d.last_file, g_d.last_jpg_bytes, g_d.last_dng, dng_bytes, stag, elapsed);
    } else {
        snprintf(resp, rsz,
            "{\"ok\":true,\"file\":\"%s\",\"bytes\":%u,\"storage\":\"%s\",\"ms\":%d}\n",
            g_d.last_file, g_d.last_jpg_bytes, stag, elapsed);
    }
}

/* --- Optional Hardware Mic Setup (MT6328 DCCMODE + 30dB PGA + Exact audio_device.xml Order) --- */
static void audio_enable_mic_mixer(int on) {
    if (!p_mixer_open || !p_mixer_get_ctl_by_name || !p_mixer_ctl_set_enum_by_string) return;
    if (!g_d.mixer) g_d.mixer = p_mixer_open(0);
    if (!g_d.mixer) return;
    void *c;
    if (on) {
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "AUD_CLK_BUF_Switch")))       p_mixer_ctl_set_enum_by_string(c, "On");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_MIC1_Mode_Select")))   p_mixer_ctl_set_enum_by_string(c, "DCCMODE");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_MIC2_Mode_Select")))   p_mixer_ctl_set_enum_by_string(c, "DCCMODE");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_ADC_1_Sel")))          p_mixer_ctl_set_enum_by_string(c, "Preamp");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_ADC_2_Sel")))          p_mixer_ctl_set_enum_by_string(c, "Preamp");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_MicSource1_Setting"))) p_mixer_ctl_set_enum_by_string(c, "ADC1");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_MicSource2_Setting"))) p_mixer_ctl_set_enum_by_string(c, "ADC1");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_ADC_1_Switch")))       p_mixer_ctl_set_enum_by_string(c, "On");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_ADC_2_Switch")))       p_mixer_ctl_set_enum_by_string(c, "On");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_Preamp1_Switch")))     p_mixer_ctl_set_enum_by_string(c, "IN_ADC1");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_Preamp2_Switch")))     p_mixer_ctl_set_enum_by_string(c, "IN_ADC1");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_PGA1_Setting")))       p_mixer_ctl_set_enum_by_string(c, "30Db");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_PGA2_Setting")))       p_mixer_ctl_set_enum_by_string(c, "30Db");
    } else {
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_Preamp1_Switch")))     p_mixer_ctl_set_enum_by_string(c, "OPEN");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_Preamp2_Switch")))     p_mixer_ctl_set_enum_by_string(c, "OPEN");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_ADC_1_Switch")))       p_mixer_ctl_set_enum_by_string(c, "Off");
        if ((c = p_mixer_get_ctl_by_name(g_d.mixer, "Audio_ADC_2_Switch")))       p_mixer_ctl_set_enum_by_string(c, "Off");
        p_mixer_close(g_d.mixer);
        g_d.mixer = NULL;
    }
}

static int start_audio_pipeline(void) {
    if (!g_d.audio_en || !p_pcm_open || !p_AMediaCodec_createCodecByName) return -1;
    audio_enable_mic_mixer(1);
    struct pcm_config cfg;
    g_d.pcm = NULL;
    g_d.audio_ch = 2;
    for (int try_ch = 2; try_ch >= 1; try_ch--) {
        memset(&cfg, 0, sizeof(cfg));
        cfg.channels = (unsigned int)try_ch;
        cfg.rate = 48000;
        cfg.period_size = 1024;
        cfg.period_count = 4;
        cfg.format = 0; /* S16_LE */
        void *p = p_pcm_open(0, 1, 0x10000000 /* PCM_IN */, &cfg);
        if (p && p_pcm_is_ready(p)) {
            g_d.pcm = p;
            g_d.audio_ch = try_ch;
            break;
        }
        if (p) p_pcm_close(p);
    }
    if (!g_d.pcm) {
        audio_enable_mic_mixer(0);
        return -2;
    }
    /* Probe 1 real PCM read before committing to an audio track in AMediaMuxer! */
    size_t probe_sz = (size_t)g_d.audio_ch * 2048;
    uint8_t *probe_buf = (uint8_t *)malloc(probe_sz);
    int prc = probe_buf ? p_pcm_read(g_d.pcm, probe_buf, (unsigned int)probe_sz) : -1;
    if (prc != 0) {
        printf("[xiaomo-camd] mic pcm_read probe failed (%d), falling back to video-only\n", prc);
        fflush(NULL);
        if (probe_buf) free(probe_buf);
        p_pcm_close(g_d.pcm); g_d.pcm = NULL;
        audio_enable_mic_mixer(0);
        return -3;
    }

    g_d.aenc = p_AMediaCodec_createCodecByName("OMX.google.aac.encoder");
    if (!g_d.aenc) {
        free(probe_buf); p_pcm_close(g_d.pcm); g_d.pcm = NULL; audio_enable_mic_mixer(0); return -4;
    }
    AMediaFormat *afmt = p_AMediaFormat_new();
    p_AMediaFormat_setString(afmt, "mime", "audio/mp4a-latm");
    p_AMediaFormat_setInt32(afmt, "sample-rate", 48000);
    p_AMediaFormat_setInt32(afmt, "channel-count", g_d.audio_ch);
    p_AMediaFormat_setInt32(afmt, "bitrate", 128000);
    p_AMediaFormat_setInt32(afmt, "aac-profile", 2 /* AAC-LC */);
    int rc = p_AMediaCodec_configure(g_d.aenc, afmt, NULL, NULL, 1);
    p_AMediaFormat_delete(afmt);
    if (rc != 0 || p_AMediaCodec_start(g_d.aenc) != 0) {
        free(probe_buf);
        p_AMediaCodec_delete(g_d.aenc); g_d.aenc = NULL;
        p_pcm_close(g_d.pcm); g_d.pcm = NULL;
        audio_enable_mic_mixer(0);
        return -5;
    }

    /* Prime AAC encoder with our probed PCM frame so OUTPUT_FORMAT_CHANGED arrives immediately */
    ssize_t iidx = p_AMediaCodec_dequeueInputBuffer(g_d.aenc, 50000);
    if (iidx >= 0) {
        size_t isz = 0;
        uint8_t *ibuf = p_AMediaCodec_getInputBuffer(g_d.aenc, (size_t)iidx, &isz);
        if (ibuf && isz >= probe_sz) {
            memcpy(ibuf, probe_buf, probe_sz);
            p_AMediaCodec_queueInputBuffer(g_d.aenc, (size_t)iidx, 0, probe_sz, 0, 0);
        }
    }
    free(probe_buf);
    for (int k = 0; k < 15 && g_d.atrack < 0; k++) {
        drain_aenc(0);
        if (g_d.atrack < 0) usleep(10000);
    }
    if (g_d.atrack < 0) {
        printf("[xiaomo-camd] AAC format timeout, falling back to video-only\n");
        fflush(NULL);
        p_AMediaCodec_stop(g_d.aenc); p_AMediaCodec_delete(g_d.aenc); g_d.aenc = NULL;
        p_pcm_close(g_d.pcm); g_d.pcm = NULL;
        audio_enable_mic_mixer(0);
        return -6;
    }

    g_d.audio_stop = 0;
    g_d.want_audio_track = 1;
    if (pthread_create(&g_d.audio_tid, NULL, audio_capture_thread, NULL) == 0) {
        g_d.audio_thread_running = 1;
        return 0;
    }
    g_d.want_audio_track = 0;
    p_AMediaCodec_stop(g_d.aenc); p_AMediaCodec_delete(g_d.aenc); g_d.aenc = NULL;
    p_pcm_close(g_d.pcm); g_d.pcm = NULL;
    audio_enable_mic_mixer(0);
    return -7;
}

/* --- Command: VIDEO_START --- */
static void cmd_video_start(int flat, int bitrate, int audio_en, char *resp, size_t rsz) {
    if (g_d.recording) {
        snprintf(resp, rsz, "{\"ok\":true,\"already_recording\":true,\"file\":\"%s\"}\n", g_d.rec_pub_path);
        return;
    }
    g_d.flat_profile = flat;
    if (bitrate >= 2000000 && bitrate <= 40000000) g_d.bitrate = bitrate;
    g_d.audio_en = audio_en;

    /* Must be in Default (non-Eng) mode for video */
    int rc = camera_open(0, 1, NULL);
    if (rc != 0) {
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"camera_open_failed\",\"rc\":%d}\n", rc);
        return;
    }

    char save_real[160], save_pub[160];
    const char *stag = "internal";
    resolve_dcim_dir(save_real, sizeof(save_real), save_pub, sizeof(save_pub), &stag);

    char ts[32];
    make_timestamp(ts, sizeof(ts));
    snprintf(g_d.rec_path, sizeof(g_d.rec_path), "%s/VID_%s%s.mp4", save_real, ts, flat ? "_FLAT" : "");
    snprintf(g_d.rec_pub_path, sizeof(g_d.rec_pub_path), "%s/VID_%s%s.mp4", save_pub, ts, flat ? "_FLAT" : "");

    g_d.venc = p_AMediaCodec_createCodecByName("OMX.MTK.VIDEO.ENCODER.AVC");
    if (!g_d.venc) {
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"hw_avc_create_failed\"}\n");
        return;
    }
    AMediaFormat *vfmt = p_AMediaFormat_new();
    p_AMediaFormat_setString(vfmt, "mime", "video/avc");
    p_AMediaFormat_setInt32(vfmt, "width", g_d.vid_w);
    p_AMediaFormat_setInt32(vfmt, "height", g_d.vid_h);
    p_AMediaFormat_setInt32(vfmt, "bitrate", g_d.bitrate);
    p_AMediaFormat_setInt32(vfmt, "frame-rate", 30);
    p_AMediaFormat_setInt32(vfmt, "i-frame-interval", 1);
    p_AMediaFormat_setInt32(vfmt, "color-format", 19); /* YUV420Planar */
    rc = p_AMediaCodec_configure(g_d.venc, vfmt, NULL, NULL, 1);
    p_AMediaFormat_delete(vfmt);
    if (rc != 0 || p_AMediaCodec_start(g_d.venc) != 0) {
        p_AMediaCodec_delete(g_d.venc); g_d.venc = NULL;
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"hw_avc_start_failed\",\"rc\":%d}\n", rc);
        return;
    }

    g_d.mux_fd = open(g_d.rec_path, O_RDWR | O_CREAT | O_TRUNC, 0664);
    if (g_d.mux_fd < 0) {
        p_AMediaCodec_stop(g_d.venc); p_AMediaCodec_delete(g_d.venc); g_d.venc = NULL;
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"open_mp4_failed\"}\n");
        return;
    }
    g_d.mux = p_AMediaMuxer_new(g_d.mux_fd, 0);
    if (p_AMediaMuxer_setOrientationHint) {
        int erot = eff_rotation();
        if (erot) p_AMediaMuxer_setOrientationHint(g_d.mux, erot);
    }
    g_d.vtrack = -1; g_d.atrack = -1; g_d.mux_started = 0;
    g_d.want_audio_track = 0;
    g_d.vid_frames = 0; g_d.enc_vpkts = 0; g_d.enc_apkts = 0;
    g_d.first_vts_ns = 0;
    g_d.rec_start_ms = mono_ms();

    /* Start optional mic AAC audio (falls back gracefully to video-only if busy) */
    int has_audio = (start_audio_pipeline() == 0);

    g_d.cdev->ops->store_meta_data_in_buffers(g_d.cdev, 0);
    g_d.recording = 1;
    rc = g_d.cdev->ops->start_recording(g_d.cdev);
    if (rc != 0) {
        g_d.recording = 0;
        if (g_d.audio_thread_running) {
            g_d.audio_stop = 1; pthread_join(g_d.audio_tid, NULL); g_d.audio_thread_running = 0;
        }
        if (g_d.aenc) { p_AMediaCodec_stop(g_d.aenc); p_AMediaCodec_delete(g_d.aenc); g_d.aenc = NULL; }
        if (g_d.pcm) { p_pcm_close(g_d.pcm); g_d.pcm = NULL; audio_enable_mic_mixer(0); }
        p_AMediaMuxer_delete(g_d.mux); g_d.mux = NULL;
        close(g_d.mux_fd); g_d.mux_fd = -1; unlink(g_d.rec_path);
        p_AMediaCodec_stop(g_d.venc); p_AMediaCodec_delete(g_d.venc); g_d.venc = NULL;
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"start_recording_failed\",\"rc\":%d}\n", rc);
        return;
    }

    set_rec_flag(1);
    snprintf(resp, rsz,
        "{\"ok\":true,\"recording\":true,\"file\":\"%s\",\"storage\":\"%s\",\"flat\":%s,\"bitrate\":%d,\"res\":\"%dx%d\",\"audio\":%s}\n",
        g_d.rec_pub_path, stag, flat ? "true" : "false", g_d.bitrate, g_d.vid_w, g_d.vid_h, has_audio ? "true" : "false");
}

/* --- Command: VIDEO_STOP --- */
static void cmd_video_stop(char *resp, size_t rsz) {
    if (!g_d.recording) {
        set_rec_flag(0);
        snprintf(resp, rsz, "{\"ok\":true,\"was_recording\":false}\n");
        return;
    }
    int64_t t_stop = mono_ms();
    int dur_ms = (int)(t_stop - g_d.rec_start_ms);

    g_d.recording = 0;
    g_d.cdev->ops->stop_recording(g_d.cdev);
    set_rec_flag(0);

    if (g_d.audio_thread_running) {
        g_d.audio_stop = 1;
        pthread_join(g_d.audio_tid, NULL);
        g_d.audio_thread_running = 0;
    }

    /* Flush video EOS */
    if (g_d.venc) {
        ssize_t iidx = p_AMediaCodec_dequeueInputBuffer(g_d.venc, 30000);
        if (iidx >= 0) p_AMediaCodec_queueInputBuffer(g_d.venc, (size_t)iidx, 0, 0, 0, 4);
        drain_venc(1);
        p_AMediaCodec_stop(g_d.venc);
        p_AMediaCodec_delete(g_d.venc);
        g_d.venc = NULL;
    }
    if (g_d.aenc) {
        p_AMediaCodec_stop(g_d.aenc);
        p_AMediaCodec_delete(g_d.aenc);
        g_d.aenc = NULL;
    }
    if (g_d.pcm) {
        p_pcm_close(g_d.pcm);
        g_d.pcm = NULL;
        audio_enable_mic_mixer(0);
    }

    if (g_d.mux) {
        printf("[mux] stopping vpkts=%d apkts=%d mux_started=%d\n", g_d.enc_vpkts, g_d.enc_apkts, g_d.mux_started);
        fflush(NULL);
        if (g_d.mux_started) p_AMediaMuxer_stop(g_d.mux);
        p_AMediaMuxer_delete(g_d.mux);
        g_d.mux = NULL;
    }
    if (g_d.mux_fd >= 0) {
        fsync(g_d.mux_fd);
        close(g_d.mux_fd);
        chmod(g_d.rec_path, 0664);
        g_d.mux_fd = -1;
    }

    uint32_t fbytes = 0;
    b_stat_t st;
    memset(&st, 0, sizeof(st));
    if (stat(g_d.rec_path, &st) == 0) fbytes = (uint32_t)st.st_size;
    if (fbytes > 1024) {
        snprintf(g_d.last_file, sizeof(g_d.last_file), "%s", g_d.rec_pub_path);
    }

    /* Restore normal photo ISP parameters while keeping preview hot-ready */
    apply_camera_params(0, NULL);

    int stop_ms = (int)(mono_ms() - t_stop);
    snprintf(resp, rsz,
        "{\"ok\":true,\"recording\":false,\"file\":\"%s\",\"bytes\":%u,\"frames\":%d,\"vpkts\":%d,\"apkts\":%d,\"duration_ms\":%d,\"stop_ms\":%d}\n",
        g_d.rec_pub_path, fbytes, g_d.vid_frames, g_d.enc_vpkts, g_d.enc_apkts, dur_ms, stop_ms);
}

/* --- Parse key=val tokens --- */
static int parse_int_arg(const char *cmd, const char *key, int defval) {
    char pat[32];
    snprintf(pat, sizeof(pat), "%s=", key);
    const char *p = strstr(cmd, pat);
    if (!p) return defval;
    return atoi(p + strlen(pat));
}

static void parse_str_arg(const char *cmd, const char *key, char *out, size_t osz) {
    char pat[32];
    snprintf(pat, sizeof(pat), "%s=", key);
    const char *p = strstr(cmd, pat);
    if (!p) return;
    p += strlen(pat);
    size_t i = 0;
    while (p[i] && p[i] != ' ' && p[i] != '\n' && p[i] != '\r' && i + 1 < osz) {
        out[i] = p[i]; i++;
    }
    out[i] = 0;
}

static void handle_command(const char *line, char *resp, size_t rsz) {
    if (strncmp(line, "status", 6) == 0) {
        const char *st = g_d.recording ? "recording" : (g_d.capturing ? "capturing" : (g_d.cam_open ? "ready" : "sleeping"));
        char sr[160], sp[160];
        const char *stag = "internal";
        resolve_dcim_dir(sr, sizeof(sr), sp, sizeof(sp), &stag);
        int extsd = is_extsd_mounted();
        snprintf(resp, rsz,
            "{\"ok\":true,\"state\":\"%s\",\"recording\":%s,\"frames\":%d,\"video_frames\":%d,"
            "\"raw_dng\":%s,\"flat\":%s,\"bitrate\":%d,\"video_res\":\"%dx%d\",\"photo_res\":\"%dx%d\","
            "\"iso\":\"%s\",\"ev\":%d,\"wb\":\"%s\",\"flash\":\"%s\",\"rotation\":%d,\"audio\":%s,"
            "\"storage_mode\":\"%s\",\"active_storage\":\"%s\",\"extsd_mounted\":%s,\"save_dir\":\"%s\",\"last_file\":\"%s\"}\n",
            st, g_d.recording ? "true" : "false", g_win.frames, g_d.vid_frames,
            g_d.raw_dng ? "true" : "false", g_d.flat_profile ? "true" : "false", g_d.bitrate,
            g_d.vid_w, g_d.vid_h, g_d.pic_w, g_d.pic_h,
            g_d.iso, g_d.ev, g_d.wb, g_d.flash, g_d.rotation,
            g_d.audio_en ? "true" : "false",
            g_d.storage_mode, stag, extsd ? "true" : "false", sp, g_d.last_file);
    } else if (strncmp(line, "photo", 5) == 0) {
        int raw = parse_int_arg(line, "raw", g_d.raw_dng);
        cmd_photo(raw, resp, rsz);
    } else if (strncmp(line, "video_start", 11) == 0) {
        int flat = parse_int_arg(line, "flat", g_d.flat_profile);
        int br = parse_int_arg(line, "bitrate", g_d.bitrate);
        int aud = parse_int_arg(line, "audio", g_d.audio_en);
        cmd_video_start(flat, br, aud, resp, rsz);
    } else if (strncmp(line, "video_stop", 10) == 0) {
        cmd_video_stop(resp, rsz);
    } else if (strncmp(line, "meter", 5) == 0) {
        cmd_meter(resp, rsz);
    } else if (strncmp(line, "preview_jpg", 11) == 0) {
        if (!g_d.cam_open) camera_open(0, 0, NULL);
        int pw = parse_int_arg(line, "w", 192);
        int pq = parse_int_arg(line, "q", 24);
        int ow = 0, oh = 0, ob = 0;
        int rc = write_preview_jpg(pw, pq, &ow, &oh, &ob);
        snprintf(resp, rsz, "{\"ok\":%s,\"jpg\":\"/run/xiaomo-preview.jpg\",\"w\":%d,\"h\":%d,\"bytes\":%d,\"rc\":%d}\n",
                 rc == 0 ? "true" : "false", ow, oh, ob, rc);
    } else if (strncmp(line, "preview", 7) == 0) {
        if (!g_d.cam_open) camera_open(0, 0, NULL);
        int rc = write_preview_images();
        snprintf(resp, rsz, "{\"ok\":%s,\"bmp\":\"/run/xiaomo-preview.bmp\",\"ppm\":\"/run/xiaomo-preview.ppm\",\"rc\":%d}\n",
                 rc == 0 ? "true" : "false", rc);
    } else if (strncmp(line, "set", 3) == 0) {
        g_d.raw_dng = parse_int_arg(line, "raw_dng", g_d.raw_dng);
        g_d.flat_profile = parse_int_arg(line, "flat", g_d.flat_profile);
        int br = parse_int_arg(line, "bitrate", g_d.bitrate);
        if (br >= 2000000 && br <= 40000000) g_d.bitrate = br;
        g_d.audio_en = parse_int_arg(line, "audio", g_d.audio_en);
        g_d.ev = parse_int_arg(line, "ev", g_d.ev);
        if (g_d.ev < -3) g_d.ev = -3;
        if (g_d.ev > 3) g_d.ev = 3;
        g_d.rotation = parse_int_arg(line, "rotation", g_d.rotation);
        parse_str_arg(line, "iso", g_d.iso, sizeof(g_d.iso));
        parse_str_arg(line, "wb", g_d.wb, sizeof(g_d.wb));
        parse_str_arg(line, "flash", g_d.flash, sizeof(g_d.flash));
        parse_str_arg(line, "storage", g_d.storage_mode, sizeof(g_d.storage_mode));
        char res[32]; res[0] = 0;
        parse_str_arg(line, "video_res", res, sizeof(res));
        if (strcmp(res, "1280x720") == 0) { g_d.vid_w = 1280; g_d.vid_h = 720; }
        else if (strcmp(res, "1920x1080") == 0) { g_d.vid_w = 1920; g_d.vid_h = 1080; }
        res[0] = 0;
        parse_str_arg(line, "photo_res", res, sizeof(res));
        if (strcmp(res, "4608x2592") == 0) { g_d.pic_w = 4608; g_d.pic_h = 2592; }
        else if (strcmp(res, "3264x2448") == 0) { g_d.pic_w = 3264; g_d.pic_h = 2448; }
        else if (strcmp(res, "4160x3120") == 0) { g_d.pic_w = 4160; g_d.pic_h = 3120; }
        g_d.params_dirty = 1;
        if (g_d.cam_open && !g_d.recording) apply_camera_params(0, NULL);
        snprintf(resp, rsz, "{\"ok\":true}\n");
    } else if (strncmp(line, "sleep", 5) == 0) {
        if (g_d.recording) {
            char tmp[256]; cmd_video_stop(tmp, sizeof(tmp));
        }
        camera_close();
        snprintf(resp, rsz, "{\"ok\":true,\"state\":\"sleeping\"}\n");
    } else if (strncmp(line, "wake", 4) == 0 || strncmp(line, "reopen", 6) == 0) {
        if (strncmp(line, "reopen", 6) == 0 && !g_d.recording) camera_close();
        int rc = camera_open(0, 0, NULL);
        snprintf(resp, rsz, "{\"ok\":%s,\"rc\":%d}\n", rc == 0 ? "true" : "false", rc);
    } else if (strncmp(line, "quit", 4) == 0) {
        if (g_d.recording) { char tmp[256]; cmd_video_stop(tmp, sizeof(tmp)); }
        g_d.running = 0;
        snprintf(resp, rsz, "{\"ok\":true,\"quitting\":true}\n");
    } else {
        snprintf(resp, rsz, "{\"ok\":false,\"error\":\"unknown_cmd\"}\n");
    }
}

static void on_sigterm(int sig) {
    (void)sig;
    g_d.running = 0;
}

int main(int argc, char **argv, char **envp) {
    (void)argc; (void)argv; (void)envp;
    signal(SIGPIPE, SIG_IGN);
    signal(SIGTERM, (void *)on_sigterm);
    signal(SIGINT, (void *)on_sigterm);

    memset(&g_d, 0, sizeof(g_d));
    memset(&g_win, 0, sizeof(g_win));
    pthread_mutex_init(&g_win.snap_mu, NULL);
    pthread_mutex_init(&g_d.mux_mu, NULL);
    g_d.running = 1;
    g_d.bitrate = 20000000;
    g_d.audio_en = 1;
    g_d.vid_w = 1920; g_d.vid_h = 1080;
    g_d.pic_w = 4160; g_d.pic_h = 3120;
    g_d.rotation = 0;
    snprintf(g_d.iso, sizeof(g_d.iso), "auto");
    snprintf(g_d.wb, sizeof(g_d.wb), "auto");
    snprintf(g_d.flash, sizeof(g_d.flash), "off");
    snprintf(g_d.storage_mode, sizeof(g_d.storage_mode), "auto");
    g_d.mux_fd = -1;

    mkdir("/data/media/0/DCIM", 0775);
    mkdir(DCIM_DIR, 0775);
    mkdir("/data/debian/run", 0777);
    set_rec_flag(0);

    /* 1. Start Binder thread pool for OMX MediaCodec callbacks */
    void *libb = dlopen("/system/lib/libbinder.so", RTLD_NOW);
    if (libb) {
        void (*ps_self)(void **out_sp) = dlsym(libb, "_ZN7android12ProcessState4selfEv");
        void (*ps_start)(void *) = dlsym(libb, "_ZN7android12ProcessState15startThreadPoolEv");
        if (ps_self && ps_start) {
            void *ps = NULL; ps_self(&ps);
            if (ps) ps_start(ps);
        }
    }

    /* 2. Load property_set, libmediandk, libtinyalsa */
    void *libcutils = dlopen("/system/lib/libcutils.so", RTLD_NOW);
    if (libcutils) p_property_set = dlsym(libcutils, "property_set");

    void *libm = dlopen("/system/lib/libmediandk.so", RTLD_NOW);
    if (libm) {
        p_AMediaCodec_createCodecByName = dlsym(libm, "AMediaCodec_createCodecByName");
        p_AMediaCodec_configure = dlsym(libm, "AMediaCodec_configure");
        p_AMediaCodec_start = dlsym(libm, "AMediaCodec_start");
        p_AMediaCodec_stop = dlsym(libm, "AMediaCodec_stop");
        p_AMediaCodec_delete = dlsym(libm, "AMediaCodec_delete");
        p_AMediaCodec_dequeueInputBuffer = dlsym(libm, "AMediaCodec_dequeueInputBuffer");
        p_AMediaCodec_getInputBuffer = dlsym(libm, "AMediaCodec_getInputBuffer");
        p_AMediaCodec_queueInputBuffer = dlsym(libm, "AMediaCodec_queueInputBuffer");
        p_AMediaCodec_dequeueOutputBuffer = dlsym(libm, "AMediaCodec_dequeueOutputBuffer");
        p_AMediaCodec_getOutputBuffer = dlsym(libm, "AMediaCodec_getOutputBuffer");
        p_AMediaCodec_releaseOutputBuffer = dlsym(libm, "AMediaCodec_releaseOutputBuffer");
        p_AMediaCodec_getOutputFormat = dlsym(libm, "AMediaCodec_getOutputFormat");
        p_AMediaFormat_new = dlsym(libm, "AMediaFormat_new");
        p_AMediaFormat_delete = dlsym(libm, "AMediaFormat_delete");
        p_AMediaFormat_setString = dlsym(libm, "AMediaFormat_setString");
        p_AMediaFormat_setInt32 = dlsym(libm, "AMediaFormat_setInt32");
        p_AMediaMuxer_new = dlsym(libm, "AMediaMuxer_new");
        p_AMediaMuxer_delete = dlsym(libm, "AMediaMuxer_delete");
        p_AMediaMuxer_addTrack = dlsym(libm, "AMediaMuxer_addTrack");
        p_AMediaMuxer_setOrientationHint = dlsym(libm, "AMediaMuxer_setOrientationHint");
        p_AMediaMuxer_start = dlsym(libm, "AMediaMuxer_start");
        p_AMediaMuxer_stop = dlsym(libm, "AMediaMuxer_stop");
        p_AMediaMuxer_writeSampleData = dlsym(libm, "AMediaMuxer_writeSampleData");
    }

    void *libta = dlopen("/system/lib/libtinyalsa.so", RTLD_NOW);
    if (libta) {
        p_mixer_open = dlsym(libta, "mixer_open");
        p_mixer_close = dlsym(libta, "mixer_close");
        p_mixer_get_ctl_by_name = dlsym(libta, "mixer_get_ctl_by_name");
        p_mixer_ctl_set_enum_by_string = dlsym(libta, "mixer_ctl_set_enum_by_string");
        p_pcm_open = dlsym(libta, "pcm_open");
        p_pcm_is_ready = dlsym(libta, "pcm_is_ready");
        p_pcm_read = dlsym(libta, "pcm_read");
        p_pcm_close = dlsym(libta, "pcm_close");
    }

    /* 3. Open Gralloc & Camera HAL module */
    void *libhw = dlopen("/system/lib/libhardware.so", RTLD_NOW);
    hw_get_module_fn hw_get_module = dlsym(libhw, "hw_get_module");
    const hw_module_t *ghmod = NULL;
    if (hw_get_module("gralloc", &ghmod) != 0 || !ghmod) {
        printf("[xiaomo-camd] FATAL: gralloc open failed\n"); return 1;
    }
    g_win.gmod = (const gralloc_module_t *)ghmod;
    if (ghmod->methods->open(ghmod, "gpu0", (hw_device_t **)&g_win.adev) != 0) {
        printf("[xiaomo-camd] FATAL: gralloc gpu0 open failed\n"); return 2;
    }
    g_win.ops.dequeue_buffer = win_deq;
    g_win.ops.enqueue_buffer = win_enq;
    g_win.ops.cancel_buffer = win_can;
    g_win.ops.set_buffer_count = win_set_cnt;
    g_win.ops.set_buffers_geometry = win_set_geo;
    g_win.ops.set_crop = win_nop_crop;
    g_win.ops.set_usage = win_set_use;
    g_win.ops.set_swap_interval = win_nop_int;
    g_win.ops.get_min_undequeued_buffer_count = win_min_undeq;
    g_win.ops.lock_buffer = win_lock;
    g_win.ops.set_timestamp = win_ts;
    for (int k = 0; k < 16; k++) g_win.ops.reserved[k] = (void *)win_ts;

    if (hw_get_module("camera", &g_d.hmod) != 0 || !g_d.hmod) {
        printf("[xiaomo-camd] FATAL: camera HAL open failed\n"); return 3;
    }
    g_d.cmod = (camera_module_t *)g_d.hmod;
    if (g_d.cmod->init) g_d.cmod->init();

    /* 4. Pre-open camera in hot-standby so first button press is instant! */
    int rc = camera_open(0, 0, NULL);
    printf("[xiaomo-camd] Native HAL1 camera hot-standby rc=%d frames=%d\n", rc, g_win.frames);
    fflush(NULL);

    /* 5. Bind Unix domain socket */
    unlink(SOCK_PATH);
    int srv = socket(AF_UNIX, SOCK_STREAM, 0);
    if (srv < 0) { printf("[xiaomo-camd] FATAL: socket failed\n"); return 4; }
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", SOCK_PATH);
    if (bind(srv, &addr, sizeof(addr)) != 0) {
        printf("[xiaomo-camd] FATAL: bind %s failed\n", SOCK_PATH); return 5;
    }
    chmod(SOCK_PATH, 0666);
    listen(srv, 8);
    printf("[xiaomo-camd] Listening on %s\n", SOCK_PATH);
    fflush(NULL);

    char req[512];
    char resp[1024];
    while (g_d.running) {
        int cli = accept(srv, NULL, NULL);
        if (cli < 0) continue;
        ssize_t n = read(cli, req, sizeof(req) - 1);
        if (n > 0) {
            req[n] = 0;
            if (strncmp(req, "get_jpg", 7) == 0) {
                if (!g_d.cam_open) camera_open(0, 0, NULL);
                int pw = parse_int_arg(req, "w", 144);
                int pq = parse_int_arg(req, "q", 20);
                int ow = 0, oh = 0, ob = 0;
                uint8_t *jbuf = encode_preview_jpg_mem(pw, pq, &ow, &oh, &ob);
                uint8_t hdr[8];
                if (jbuf && ob > 0) {
                    put_u32(hdr + 0, (uint32_t)ob);
                    put_u16(hdr + 4, (uint16_t)ow);
                    put_u16(hdr + 6, (uint16_t)oh);
                    write_all(cli, hdr, 8);
                    write_all(cli, jbuf, (size_t)ob);
                    free(jbuf);
                } else {
                    memset(hdr, 0, 8);
                    write_all(cli, hdr, 8);
                }
            } else {
                resp[0] = 0;
                handle_command(req, resp, sizeof(resp));
                write_all(cli, resp, strlen(resp));
            }
        }
        close(cli);
    }

    if (g_d.recording) { char tmp[256]; cmd_video_stop(tmp, sizeof(tmp)); }
    close(srv);
    unlink(SOCK_PATH);
    set_rec_flag(0);
    camera_close();
    if (g_win.snap_yuv) free(g_win.snap_yuv);
    g_win.adev->common.close(&g_win.adev->common);
    return 0;
}

__attribute__((used)) void _start_c(void *raw_args) {
    static void * const structors[4] = { 0, 0, 0, 0 };
    __libc_init(raw_args, NULL, main, (void *)structors);
}
__attribute__((naked)) void _start(void) {
    __asm__ volatile("mov r0, sp\n bl _start_c\n 1: b 1b\n");
}
