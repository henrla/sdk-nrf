# NCSDK-36190: HCI bytes lost with hci_uart_async on the nRF5340 DK network core

Zephyr's unmodified `samples/bluetooth/hci_uart_async` sample, on the nRF5340 DK network core, intermittently
loses HCI commands when the UART is idle between packets. With `CONFIG_UART_0_NRF_ASYNC_LOW_POWER=n` added,
and no other change, nothing is lost.

## Results

The same host script with the same seed was run against both builds, on the same nRF5340 DK.

| Build                                         | Failed commands |
|-----------------------------------------------|-----------------|
| Driver defaults (`UART_0_NRF_ASYNC_LOW_POWER=y`) | 43 of 10000, 5 of 3000, 45 of 3000 |
| `CONFIG_UART_0_NRF_ASYNC_LOW_POWER=n`         | 0 of 10000, 0 of 3000 |

Almost all failures are commands that get no Command Complete within 1 second (`timeout`), often two in a row.
A few are `wrong_opcode`: a Command Complete arrives for an earlier command. The failure rate varies between
runs, so use at least 3000 commands.

The generated `.config` files of the two builds differ only in `CONFIG_UART_0_NRF_ASYNC_LOW_POWER`.
`CONFIG_PM_DEVICE` is off in both.

## Hypothesis

With `CONFIG_PM_DEVICE` off, `CONFIG_UART_0_NRF_ASYNC_LOW_POWER` defaults to `y`. The driver then disables the
UARTE when it is idle and moves the pins to the `sleep` pinctrl state. `hci_uart_async` re-enables RX for every
H4 chunk (packet type, header, payload), so this happens between and within packets.

In the board's `uart0_sleep` state (`nrf5340dk_nrf5340_cpunet-pinctrl.dtsi`), TX (P1.01) has a pull-up, but RTS
(P0.11) has no bias and floats. If the host sees CTS asserted while the UARTE is disabled, it sends bytes that
nobody receives. This hasn't been confirmed with a logic analyzer: a trace of P0.11 and P1.00 around a failed
command would show it.

For comparison, a dragoon EBQ setup on the nRF5340 DK works around the same issue by adding a pull-up on RTS in
the sleep state. It's not understood why sleep-state pull-ups are enough on nRF54L15 but not here.

## Setup

- nRF5340 DK (PCA10095), connected over USB. No other wiring.
- The sample's default `app.overlay`: `uart0` at 1 Mbaud with `hw-flow-control`, on the network core.
  The app core runs `empty_app_core` (sysbuild `SB_CONFIG_APPCORE_EMPTY=y`).
- Host: Linux, Python 3 with `pyserial`.

Revisions used for the results above:

| Repository  | Revision |
|-------------|----------|
| sdk-nrf     | `0263d059bc57290bfd04e15c120a7e2a792eaf9a` (main; only an unrelated UTP sample commit on top) |
| sdk-zephyr  | `4f3b72c6791acef9a4230a8b34b83e1db268b806` |
| hal_nordic  | `36ffe23f3461974f1591bdcbe42f18b727b9c735` |
| sdk-nrfxlib | `8300c9ce50f9ce075d2f8ebf50ccdd9c7d1549f0` |

sdk-nrf main at `89810109aa` pins newer sdk-zephyr and hal_nordic revisions. Between the two, the only change in
`drivers/serial/uart_nrfx_uarte.c` is baud rate setup, and hal_nordic has no UARTE changes.

## Steps

From the root of an NCS workspace. Replace `<SNR>` with the DK's J-Link serial number.

1. Build both variants:

   ```
   west build -p always -b nrf5340dk/nrf5340/cpunet --sysbuild -d build_default \
       zephyr/samples/bluetooth/hci_uart_async -- -DSB_CONFIG_APPCORE_EMPTY=y

   west build -p always -b nrf5340dk/nrf5340/cpunet --sysbuild -d build_no_low_power \
       zephyr/samples/bluetooth/hci_uart_async -- -DSB_CONFIG_APPCORE_EMPTY=y \
       -Dhci_uart_async_CONFIG_UART_0_NRF_ASYNC_LOW_POWER=n
   ```

2. Flash the default build and run the host script. It probes the given ports with HCI Reset and uses the one
   that answers:

   ```
   west flash -d build_default --dev-id <SNR> --erase
   python3 nrf/ncsdk-36190-repro/hci_stress.py /dev/serial/by-id/usb-SEGGER_J-Link_00<SNR>-if0* -n 3000
   ```

   Expected: `RESULT: <n> of 3000 commands failed`, with `n` greater than 0.

3. Flash the build with low power off and run the same command:

   ```
   west flash -d build_no_low_power --dev-id <SNR> --erase
   python3 nrf/ncsdk-36190-repro/hci_stress.py /dev/serial/by-id/usb-SEGGER_J-Link_00<SNR>-if0* -n 3000
   ```

   Expected: `RESULT: 0 of 3000 commands failed`.

## What the script does

`hci_stress.py` opens the port at 1 Mbaud with RTS/CTS flow control. It sends random commands from a fixed set
(Reset, Set Event Mask, LE Set Event Mask, LE Read Buffer Size, Read Local Version, Read BD_ADDR, and a 32-byte
LE Set Advertising Data), with a random idle gap of 0 to 100 ms before each. It waits for the matching Command
Complete for up to 1 second. After a failure, it waits 200 ms, flushes input and sends a Reset, then continues.
`--seed` makes the command sequence repeatable.

Short gaps alone don't trigger the failure: an earlier run with gaps of at most 20 ms passed 1000 of 1000.
