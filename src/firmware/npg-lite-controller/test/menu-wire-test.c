/* Host-only parser checkpoint. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "myogrip_wire.h"

static void check_ble(void)
{
    mg_command_t command = {0};
    char menu[] = "@ 123 7 42 0 2 4 2 0 0 4 1 2 3 4\n";
    char key[] = "K 4294967295 42 1 0\n";
    assert(mg_parse_ble_write(menu, strlen(menu), &command));
    assert(command.code == '@' && command.menu.menu_id == 42 && command.revision == 7);
    assert(mg_parse_ble_write(key, strlen(key), &command));
    assert(command.code == 'K' && command.boot == UINT32_MAX && command.session == 42);
    for (const char *p = "rfehvx?m"; *p; p++) {
        char single[] = {*p, '\n'};
        assert(mg_parse_ble_write(single, sizeof(single), &command));
        assert(command.code == *p && !command.boot && !command.ble_epoch);
    }
    char bad[][40] = {"", "\n", "r", "r\nf\n", "K 123 4 1 32\n", "K 7 1 1 0\r\n",
                      "K 4294967296 1 1 0\n", "@ 1 2\n", "t\n", "START\n"};
    for (unsigned i = 0; i < sizeof(bad) / sizeof(bad[0]); i++)
        assert(!mg_parse_ble_write(bad[i], strlen(bad[i]), &command));
    char embedded[] = "K 1 2 3 4\0r\n";
    char oversized[193] = {0};
    assert(!mg_parse_ble_write(embedded, sizeof(embedded) - 1, &command));
    assert(!mg_parse_ble_write(oversized, sizeof(oversized), &command));
    assert(command.code == 'm');
    puts("PASS: BLE accepts one bounded dashboard command per write");
}

int main(void)
{
    check_ble();
    mg_command_t command = {0};
    assert(mg_parse_menu_line("@ 123 7 42 0 2 4 2 0 0 4 1 2 3 4", &command));
    assert(command.boot == 123 && command.revision == 7 && command.menu.menu_id == 42);
    assert(command.menu.adaptive_count == 2 && command.menu.adaptive[0] == MG_GRIP_LATERAL);
    assert(command.menu.full_count == 4 && command.menu.full[0] == MG_GRIP_POWER);
    const char *bad[] = {
        "@", "@ -1", "@ 99999999999999999999999999",
        "@ 123 7 0 0 2 4 2 0 0 4 1 2 3 4",
        "@ 123 7 42 0 5 4 2 0 0 4 1 2 3 4",
        "@ 123 7 42 0 2 4 2 0 0 0 1 2 3 4",
        "@ 123 7 42 0 2 4 2 0 0 4 1 2 3 4 extra"
    };
    for (unsigned i=0; i<sizeof(bad)/sizeof(bad[0]); i++) {
        command.code = '?';
        assert(!mg_parse_menu_line(bad[i], &command));
        assert(command.code == '?');
    }
    puts("PASS: bounded menu parser and atomic rejection");
}
