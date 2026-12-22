#include "myogrip_ble.h"
#include "myogrip_wire.h"
#include "host/ble_hs.h"
#include "host/ble_hs_mbuf.h"
#include "freertos/task.h"
#include <stdatomic.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint32_t epoch;
    TickType_t created;
    uint16_t length;
    char text[768];
} telemetry_t;

uint16_t mg_ble_handle;
static QueueHandle_t command_queue, telemetry_queue;
static atomic_uint active_epoch;
static atomic_uint connection_handle;

/* Only the NimBLE host changes subscription and pairing state. A restored
 * subscription alone must never start transmission on a new connection. */
static uint32_t generation;
static uint16_t reader = BLE_HS_CONN_HANDLE_NONE;
static uint16_t subscriber = BLE_HS_CONN_HANDLE_NONE;

uint32_t mg_ble_epoch(void)
{
    return atomic_load(&active_epoch);
}

static void refresh_subscription(void)
{
    if (reader == BLE_HS_CONN_HANDLE_NONE || reader != subscriber) {
        atomic_store(&active_epoch, 0);
    } else if (!mg_ble_epoch()) {
        if (++generation == 0) ++generation;
        atomic_store(&connection_handle, reader);
        atomic_store(&active_epoch, generation);
    }
}

void mg_ble_disconnect(void)
{
    subscriber = reader = BLE_HS_CONN_HANDLE_NONE;
    refresh_subscription();
}

void mg_ble_subscribe(uint16_t connection, bool enabled)
{
    subscriber = enabled ? connection : BLE_HS_CONN_HANDLE_NONE;
    refresh_subscription();
}

static bool authenticated(uint16_t connection)
{
    struct ble_gap_conn_desc desc;
    return ble_gap_conn_find(connection, &desc) == 0 &&
           desc.sec_state.encrypted && desc.sec_state.authenticated;
}

int mg_ble_access(uint16_t connection, uint16_t attribute,
                  struct ble_gatt_access_ctxt *ctxt, void *arg)
{
    if (!authenticated(connection)) return BLE_ATT_ERR_INSUFFICIENT_AUTHEN;
    if (!command_queue) return BLE_ATT_ERR_INSUFFICIENT_RES;
    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {
        static const char version[] = "CAVIA/1";
        if (os_mbuf_append(ctxt->om, version, sizeof(version) - 1))
            return BLE_ATT_ERR_INSUFFICIENT_RES;
        reader = connection;
        refresh_subscription();
        return 0;
    }
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR || connection != subscriber ||
        !mg_ble_epoch()) return BLE_ATT_ERR_WRITE_NOT_PERMITTED;

    char line[192];
    uint16_t length = OS_MBUF_PKTLEN(ctxt->om);
    uint16_t copied;
    if (!length || length > sizeof(line)) return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    if (ble_hs_mbuf_to_flat(ctxt->om, line, sizeof(line), &copied) || copied != length)
        return BLE_ATT_ERR_UNLIKELY;
    mg_command_t command;
    if (!mg_parse_ble_write(line, length, &command)) return BLE_ATT_ERR_VALUE_NOT_ALLOWED;
    command.ble_epoch = mg_ble_epoch();
    return xQueueSend(command_queue, &command, 0) == pdPASS
        ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

/* A single producer formats once for USB and the bounded BLE queue. */
const char *mg_ble_format(const char *tag, const char *format, ...)
{
    static telemetry_t line;
    line.epoch = mg_ble_epoch();
    line.created = xTaskGetTickCount();
    int prefix = snprintf(line.text, sizeof(line.text), "%s: ", tag);
    if (prefix < 0 || prefix >= sizeof(line.text)) return "";
    va_list args;
    va_start(args, format);
    int size = vsnprintf(line.text + prefix, sizeof(line.text) - prefix, format, args);
    va_end(args);
    if (line.epoch && size > 0 && size < sizeof(line.text) - prefix) {
        line.length = prefix + size;
        xQueueSend(telemetry_queue, &line, 0);
    }
    return line.text + prefix;
}

static bool current(const telemetry_t *line)
{
    return line->epoch == mg_ble_epoch() &&
        xTaskGetTickCount() - line->created < pdMS_TO_TICKS(200);
}

static void telemetry_task(void *arg)
{
    telemetry_t line;
    uint8_t fragment[256];
    uint8_t id = 0;
    for (;;) {
        xQueueReceive(telemetry_queue, &line, portMAX_DELAY);
        uint16_t connection = atomic_load(&connection_handle);
        if (!current(&line) || !authenticated(connection)) continue;
        uint16_t mtu = ble_att_mtu(connection);
        if (mtu < 23) continue;
        /* Three ATT bytes, then line ID and final/index byte. */
        size_t capacity = mtu - 5;
        if (capacity > sizeof(fragment) - 2) capacity = sizeof(fragment) - 2;
        fragment[0] = ++id;
        uint8_t index = 0;
        for (size_t offset = 0; offset < line.length && current(&line);) {
            size_t count = line.length - offset;
            if (count > capacity) count = capacity;
            fragment[1] = index | (offset + count == line.length ? 0x80 : 0);
            memcpy(fragment + 2, line.text + offset, count);
            struct os_mbuf *om = ble_hs_mbuf_from_flat(fragment, count + 2);
            if (!om) {
                vTaskDelay(pdMS_TO_TICKS(5));
                continue;
            }
            if (ble_gatts_notify_custom(connection, mg_ble_handle, om)) break;
            offset += count;
            index++;
        }
    }
}

void mg_ble_init(QueueHandle_t commands)
{
    telemetry_queue = xQueueCreate(12, sizeof(telemetry_t));
    if (telemetry_queue && xTaskCreate(telemetry_task, "cavia_ble", 4096,
                                      NULL, 3, NULL) == pdPASS) {
        command_queue = commands;
    } else {
        ESP_LOGE("CAVIA", "BLE dashboard unavailable");
    }
}
