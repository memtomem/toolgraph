"""aws_table.py <site-packages/botocore>: writes aws.json.gz, what boto3's clients can do.

The names of the operations of each service, and the host names that differ from the service name,
come from botocore's own service files (Apache License 2.0). Run it again for a newer botocore. The
analyser needs the table when a package makes its tools from ``dir(boto3.client(...))``.
"""

import gzip
import json
import re
import sys
from functools import cache
from pathlib import Path

TABLE = Path(__file__).with_name("aws.json.gz")


def snake(name: str) -> str:
    """The method name of an operation, by botocore's rule: ``ListWebACLs`` is ``list_web_acls``."""
    if plural := re.search(r"[A-Z]{2,}s$", name):
        name = f"{name[: plural.start()]}_{plural.group().lower()}"
    name = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name.replace("iSCSI", "Iscsi"))
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()


@cache
def table() -> dict:
    return json.loads(gzip.decompress(TABLE.read_bytes()))


def build(botocore: Path) -> dict:
    hosts, operations = {}, {}
    for service in sorted(p for p in (botocore / "data").iterdir() if p.is_dir()):
        versions = sorted(service.glob("*/service-2.json.gz"))
        if not versions:
            continue
        found = json.loads(gzip.decompress(versions[-1].read_bytes()))
        host = found["metadata"]["endpointPrefix"]
        if host != service.name:
            hosts[service.name] = host
        operations[service.name] = " ".join(snake(name) for name in sorted(found["operations"]))
    return {"hosts": hosts, "operations": operations}


if __name__ == "__main__":
    made = json.dumps(build(Path(sys.argv[1])), separators=(",", ":")).encode()
    TABLE.write_bytes(gzip.compress(made, 9, mtime=0))
