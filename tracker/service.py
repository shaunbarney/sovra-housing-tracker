"""Install the Linux keyless feed reader as a user service."""

import os
import subprocess
import sys
from pathlib import Path

SERVICE = "sovra-housing.service"


def specifiers(value):
    text = str(value)
    if "\n" in text or "\r" in text:
        raise ValueError("Scanner paths and URLs may not contain newlines.")
    return text.replace("%", "%%")


def quoted(value):
    text = specifiers(value).replace("\\", "\\\\").replace('"', '\\"')
    return '"' + text.replace("$", "$$") + '"'


def unit(root, python, data, sovra_data, plugin_id, feed, xml_source=None):
    args = [python, "-m", "tracker", "--data", data]
    if sovra_data is not None:
        args.extend(["--with-sovra", "--sovra-data", sovra_data, "--plugin-id", plugin_id])
    args.extend(["run", "--feed", feed])
    if xml_source:
        args.extend(["--xml-source", xml_source])
    return "\n".join([
        "[Unit]",
        "Description=Sovra housing listing scanner",
        "[Service]",
        "Type=simple",
        "WorkingDirectory=" + specifiers(root),
        "ExecStart=" + " ".join(quoted(arg) for arg in args),
        "Restart=on-failure",
        "RestartSec=10min",
        "NoNewPrivileges=yes",
        "UMask=0077",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def install(data, sovra_data, plugin_id, feed, xml_source=None):
    if not sys.platform.startswith("linux"):
        raise ValueError("Install-service requires Linux with a systemd user session.")
    if sovra_data is not None and not (sovra_data / "plugins").is_dir():
        raise ValueError("Open the Homes plugin in Sovra before installing the scanner.")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    service_path = config / "systemd/user" / SERVICE
    root = Path(__file__).resolve().parent.parent
    contents = unit(root, Path(sys.executable), data, sovra_data, plugin_id, feed, xml_source)
    if service_path.is_symlink() or (service_path.exists() and not service_path.is_file()):
        raise ValueError("The scanner unit must be a regular file.")
    if service_path.exists() and service_path.read_text() != contents:
        raise ValueError("A different scanner service is installed. Disable and move its unit before changing settings.")
    if not service_path.exists():
        service_path.parent.mkdir(parents=True, exist_ok=True)
        with service_path.open("x") as stream:
            stream.write(contents)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", SERVICE], check=True)
    print("Daily housing scanner started. Leave the user session active for background scans.")
