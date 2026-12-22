#ifndef MYOGRIP_SERVO_TEST_H
#define MYOGRIP_SERVO_TEST_H

#include "esp_err.h"
#include "myogrip_fsm.h"

esp_err_t myogrip_servo_test_init(void);
esp_err_t myogrip_servo_test_start(void);

void myogrip_servo_test_tick(uint64_t now_ms);
void myogrip_servo_follow(const mg_fsm_t *fsm);
void myogrip_servo_idle(void);

#endif