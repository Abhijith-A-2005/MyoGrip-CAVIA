#pragma once

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "host/ble_gatt.h"

extern uint16_t mg_ble_handle;
void mg_ble_init(QueueHandle_t commands);
void mg_ble_disconnect(void);
void mg_ble_subscribe(uint16_t connection, bool enabled);
int mg_ble_access(uint16_t connection, uint16_t attribute,
                  struct ble_gatt_access_ctxt *ctxt, void *arg);
uint32_t mg_ble_epoch(void);
const char *mg_ble_format(const char *tag, const char *format, ...)
    __attribute__((format(printf, 2, 3)));

/* Only the acquisition task produces these lines. Evaluate arguments once. */
#define MG_LOG(level, tag, ...) do {                                      \
    if (mg_ble_epoch()) {                                                 \
        ESP_LOG##level(tag, "%s", mg_ble_format(tag, __VA_ARGS__));       \
    } else {                                                              \
        ESP_LOG##level(tag, __VA_ARGS__);                                 \
    }                                                                     \
} while (0)
