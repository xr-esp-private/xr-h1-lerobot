// Jazzy's rclpy callback drops the publisher GID. Read it from rcl directly.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include <rcl/error_handling.h>
#include <rcl/subscription.h>
#include <rmw/serialized_message.h>

typedef struct {
    rmw_serialized_message_t message;
} xr_sample_reader;

void *xr_sample_reader_create(void)
{
    xr_sample_reader *reader = calloc(1, sizeof(*reader));
    if (!reader) {
        return NULL;
    }
    reader->message = rmw_get_zero_initialized_serialized_message();
    rcutils_allocator_t allocator = rcutils_get_default_allocator();
    if (rmw_serialized_message_init(&reader->message, 512, &allocator) != RMW_RET_OK) {
        free(reader);
        return NULL;
    }
    return reader;
}

void xr_sample_reader_destroy(void *handle)
{
    xr_sample_reader *reader = handle;
    rmw_ret_t result = rmw_serialized_message_fini(&reader->message);
    (void)result;
    free(reader);
}

size_t xr_sample_gid_size(void)
{
    return RMW_GID_STORAGE_SIZE;
}

int xr_sample_take(void *handle, void *subscription, uint8_t *gid, int32_t *value)
{
    xr_sample_reader *reader = handle;
    rmw_message_info_t info = rmw_get_zero_initialized_message_info();
    rcl_ret_t result = rcl_take_serialized_message(subscription, &reader->message, &info, NULL);
    if (result == RCL_RET_SUBSCRIPTION_TAKE_FAILED) {
        return 0;
    }
    if (result != RCL_RET_OK) {
        rcl_reset_error();
        return -result;
    }
    memcpy(gid, info.publisher_gid.data, RMW_GID_STORAGE_SIZE);
    if (value) {
        // The standard Int32 ROS message contains one CDR-aligned field.
        const uint8_t *data = reader->message.buffer;
        if (reader->message.buffer_length < 8 || data[0] != 0 || data[1] > 1) {
            return -1;
        }
        uint32_t bits = 0;
        for (int i = 0; i < 4; ++i) {
            bits = (bits << 8) | data[4 + (data[1] ? 3 - i : i)];
        }
        memcpy(value, &bits, sizeof(bits));
    }
    return 1;
}
