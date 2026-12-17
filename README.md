# UDP bridge for SDV Runtime

`main.py` exchanges UDP datagrams with Modelica or another simulation tool. It connects to the KUKSA Databroker built into SDV Runtime through its VAL v1 gRPC API. The bridge publishes incoming UDP data as `CURRENT` values and forwards subscribed `CURRENT` updates over UDP.

Start SDV Runtime and set `broker.host` and `broker.port` in `config.yaml` to its VAL v1 endpoint. The example uses `127.0.0.1:55555`. Register the custom `Vehicle.Modelica.Interface.*` VSS signals in SDV Runtime or replace those paths with signals available in your runtime.

Install the dependencies and start the bridge from the repository root.

```sh
python -m pip install -r requirements.txt
python main.py config.yaml
```

- `udp_listen` binds a local UDP address and publishes each decoded value to `in_path`.
- `udp_send` sends subscribed updates from `out_path` to the configured UDP destination.
- `dtype` defines the UDP encoding. The bridge supports `float32le`, `uint32`, `uint8`, `bool`, `text`, and `float_text`.

## Manual testing

| Script | Purpose |
| --- | --- |
| `modelica-mock/udp_modelica_placeholder.py` | Simulate Modelica by relaying UDP from port `50001` back to port `50000` by default. |
| `test_subscription.py` | Watch `CURRENT` and `TARGET` updates over VAL v1 and optionally write a test value to trigger a round trip. |
| `listen_target_value.py` | Diagnose UDP output by printing the datagrams received on port `50001`. |

### Round-trip test without Modelica

Start SDV Runtime with the `uint8` example signals registered and writable as `CURRENT` values. The test sends `Vehicle.Modelica.Interface.Egress` to UDP port `50001`, then the mock relays it to port `50000`, where the bridge publishes it to `Vehicle.Modelica.Interface.Ingress`.

Run the commands below from the repository root in separate terminals.

1. In terminal 1, start the Modelica mock and wait for it to log that it is listening on port `50001`.

   ```sh
   python modelica-mock/udp_modelica_placeholder.py --listen 127.0.0.1 --port 50001 --send-host 127.0.0.1 --send-port 50000
   ```

2. In terminal 2, run `python main.py config.yaml`. Wait for the bridge to start its UDP listeners and subscribe to the outgoing signals.
3. In terminal 3, run the subscription test with a `uint8` value that differs from the current `Egress` and `Ingress` values.

   ```sh
   python test_subscription.py --publish-egress 42
   ```

The test subscribes to `Vehicle.Modelica.Interface.Ingress` and then writes `42` to `Vehicle.Modelica.Interface.Egress`. The mock should log that it forwarded one byte, and terminal 3 should report a `CURRENT` update with value `42` for `Ingress`.

The test reads the SDV Runtime address from `broker.host` and `broker.port` in `config.yaml`. Use `--config` to select a different configuration file or `--host` and `--port` to override the endpoint. If your signal paths differ from the example, use `--path` for `in_path` and `--egress-path` for `out_path`. For a read-only subscription, omit `--publish-egress` and pass the signal to watch with `--path`.

### Optional UDP output check

To inspect the outgoing UDP bytes, stop the mock with `Ctrl+C` to free port `50001`, then run `python listen_target_value.py` in terminal 1. Stop the subscription test in terminal 3 and rerun it with `python test_subscription.py --publish-egress 43`. Terminal 1 should print `Decoded uint8: 43`.

When finished, stop the running scripts with `Ctrl+C` in their respective terminals.
