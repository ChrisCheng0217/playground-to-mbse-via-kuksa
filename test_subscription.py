import argparse

from kuksa_client.grpc import Datapoint, Field, SubscribeEntry, View, VSSClient

from main import load_config


SUBSCRIPTION_PATH = "Vehicle.Cabin.Door.Row1.PassengerSide.Window.Position"
INGRESS_PATH = "Vehicle.Modelica.Interface.Ingress"
EGRESS_PATH = "Vehicle.Modelica.Interface.Egress"


def main():
    parser = argparse.ArgumentParser(description="Subscribe to SDV Runtime signals over VAL v1")
    parser.add_argument("--config", default="config.yaml", help="Bridge configuration (default: config.yaml)")
    parser.add_argument("--host", help="Override broker.host from the configuration")
    parser.add_argument("--port", type=int, help="Override broker.port from the configuration")
    parser.add_argument("--path", help="VSS path to watch (defaults to the example Ingress when publishing)")
    parser.add_argument("--publish-egress", type=int, metavar="UINT8", help="Write one test value after subscribing")
    parser.add_argument("--egress-path", default=EGRESS_PATH, help="VSS path to write when publishing")
    args = parser.parse_args()

    pending_value = args.publish_egress
    if pending_value is not None and not 0 <= pending_value <= 255:
        parser.error("--publish-egress must be between 0 and 255")

    broker = load_config(args.config)["broker"]
    host = args.host or broker["host"]
    port = args.port if args.port is not None else int(broker["port"])
    path = args.path or (INGRESS_PATH if pending_value is not None else SUBSCRIPTION_PATH)
    entry = SubscribeEntry(path, View.FIELDS, (Field.VALUE, Field.ACTUATOR_TARGET))

    with VSSClient(host, port) as client:
        for updates in client.subscribe(entries=[entry]):
            for update in updates:
                if update.entry.value is not None:
                    print(f"Current value for {update.entry.path} is now: {update.entry.value}")
                if update.entry.actuator_target is not None:
                    print(f"Target value for {update.entry.path} is now: {update.entry.actuator_target}")
            if pending_value is not None:
                # The first response confirms that the subscription is active.
                client.set_current_values({args.egress_path: Datapoint(pending_value)}, timeout=5)
                print(f"Published CURRENT {args.egress_path} = {pending_value}")
                pending_value = None

    if pending_value is not None:
        raise SystemExit("The subscription ended before the test value could be published.")


if __name__ == "__main__":
    main()
