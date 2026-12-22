"""The package's MCP tools over the fake adapter, so that they can leak on purpose."""

import argparse

from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.governed.server import add_server_options, serve


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--faults", default="", help="comma-separated, such as read,search")
    add_server_options(parser)
    options = parser.parse_args()
    serve(FakeAdapter([Fault(name) for name in options.faults.split(",") if name]), options)


if __name__ == "__main__":
    main()
