#include "myogrip_servo_test.h"

#include <stdint.h>
#include <stdbool.h>
#include <math.h>

#include "driver/gpio.h"
#include "driver/ledc.h"
#include "esp_log.h"


/* NPG Lite A3 = ESP32-C6 GPIO3 */
#define SERVO_GPIO          GPIO_NUM_3

#define SERVO_FREQUENCY     50
#define SERVO_PERIOD_US     20000U

#define SERVO_RESOLUTION    LEDC_TIMER_14_BIT
#define SERVO_DUTY_MAX      (1UL << 14)

#define SERVO_TIMER         LEDC_TIMER_0
#define SERVO_CHANNEL       LEDC_CHANNEL_0

static const char *TAG = "MYOGRIP_SERVO";

static bool s_initialized = false;
/* Bench endpoints; exchange these values if the horn closes in reverse. */
#define SERVO_OPEN_US   1200
#define SERVO_CLOSED_US 1700

static uint32_t s_last_pulse;
static bool s_grip_active;
static unsigned s_test_step;
static uint64_t s_next_step_ms;


/* Convert pulse width in microseconds into LEDC duty. */
static esp_err_t servo_set_pulse(uint32_t pulse_us)
{
    if (!s_initialized) {
        return ESP_ERR_INVALID_STATE;
    }

    /* Restrict this test to a conservative range. */
    if (pulse_us < 1000U || pulse_us > 2000U) {
        return ESP_ERR_INVALID_ARG;
    }

    if (pulse_us == s_last_pulse) return ESP_OK;

    uint32_t duty = (uint32_t)(
        ((uint64_t)pulse_us * SERVO_DUTY_MAX
         + SERVO_PERIOD_US / 2U) / SERVO_PERIOD_US
    );

    esp_err_t err = ledc_set_duty(
        LEDC_LOW_SPEED_MODE,
        SERVO_CHANNEL,
        duty
    );

    if (err != ESP_OK) {
        return err;
    }

    err = ledc_update_duty(LEDC_LOW_SPEED_MODE, SERVO_CHANNEL);
    if (err == ESP_OK) s_last_pulse = pulse_us;
    return err;
}


/* Initialize the PWM peripheral without moving the servo. */
esp_err_t myogrip_servo_test_init(void)
{
    if (s_initialized) {
        return ESP_OK;
    }

    ledc_timer_config_t timer_config = {
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .duty_resolution = SERVO_RESOLUTION,
        .timer_num = SERVO_TIMER,
        .freq_hz = SERVO_FREQUENCY,
        .clk_cfg = LEDC_USE_XTAL_CLK
    };

    esp_err_t err = ledc_timer_config(&timer_config);

    if (err != ESP_OK) {
        ESP_LOGE(TAG, "LEDC timer initialization failed: %s",
                 esp_err_to_name(err));
        return err;
    }

    ledc_channel_config_t channel_config = {
        .gpio_num = SERVO_GPIO,
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .channel = SERVO_CHANNEL,
        .intr_type = LEDC_INTR_DISABLE,
        .timer_sel = SERVO_TIMER,
        .duty = 0,
        .hpoint = 0
    };

    err = ledc_channel_config(&channel_config);

    if (err != ESP_OK) {
        ESP_LOGE(TAG, "LEDC channel initialization failed: %s",
                 esp_err_to_name(err));
        return err;
    }

    s_initialized = true;

    ESP_LOGI(TAG, "Servo PWM initialized on GPIO%d at 50Hz",
             (int)SERVO_GPIO);

    return ESP_OK;
}


/* After initialization, only the ADC task calls this driver. */
void myogrip_servo_idle(void)
{
    s_test_step = 0;
    s_grip_active = false;
    if (s_initialized && s_last_pulse) {
        ESP_ERROR_CHECK(ledc_stop(LEDC_LOW_SPEED_MODE, SERVO_CHANNEL, 0));
        s_last_pulse = 0;
    }
}

esp_err_t myogrip_servo_test_start(void)
{
    if (!s_initialized || s_test_step || s_grip_active) return ESP_ERR_INVALID_STATE;
    s_test_step = 1;
    s_next_step_ms = 0;
    return ESP_OK;
}

void myogrip_servo_test_tick(uint64_t now_ms)
{
    static const uint16_t pulses[] = {1500, 1000, 1700, 1200};
    static const unsigned delays_ms[] = {1000, 800, 800, 1000};
    if (!s_test_step || now_ms < s_next_step_ms) return;
    unsigned i = s_test_step - 1;
    if (i == sizeof(pulses) / sizeof(pulses[0])) {
        s_test_step = 0;
        ESP_LOGI(TAG, "Test complete. Last pulse remains active.");
        return;
    }
    ESP_ERROR_CHECK(servo_set_pulse(pulses[i]));
    ESP_LOGI(TAG, "Commanded pulse: %u us", (unsigned)pulses[i]);
    s_next_step_ms = now_ms + delays_ms[i];
    s_test_step++;
}

void myogrip_servo_follow(const mg_fsm_t *fsm)
{
    if (!s_initialized) return;
    bool confirmed = fsm->active_grip != MG_GRIP_NONE &&
        (fsm->state == MG_CLOSING || fsm->state == MG_HOLDING ||
         fsm->state == MG_OPENING);
    /* The final HE tick clears active_grip as it reaches zero in FULL. */
    bool finished_return = s_grip_active && fsm->state == MG_FULL &&
        fsm->grip_progress == 0.0f;
    s_grip_active = confirmed;
    if (!confirmed && !finished_return) return;

    float progress = fsm->grip_progress;
    if (!isfinite(progress) || progress < 0.0f || progress > 1.0f) {
        myogrip_servo_idle();
        return;
    }
    int pulse_us = SERVO_OPEN_US +
        (int)lroundf(progress * (SERVO_CLOSED_US - SERVO_OPEN_US));
    ESP_ERROR_CHECK(servo_set_pulse((uint32_t)pulse_us));
}