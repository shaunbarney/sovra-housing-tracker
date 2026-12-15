"""Install the Linux companion as a user service with an encrypted API key."""

import getpass
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .provider import Bayut

SERVICE = "sovra-housing.service"
CREDENTIAL = "housing-api-key"


def key():
    supplied = os.environ.get("SOVRA_HOUSING_API_KEY")
    if supplied:
        return supplied
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if directory:
        return (Path(directory) / CREDENTIAL).read_text().strip()
    return None


def specifiers(value):
    text = str(value)
    if "\n" in text or "\r" in text:
        raise ValueError("The scanner directory may not contain newlines.")
    return text.replace("%", "%%")


def quoted(value):
    # ExecStart's variable expansion is independent of unit-file specifiers.
    text = specifiers(value).replace("\\", "\\\\").replace('"', '\\"')
    return '"' + text.replace("$", "$$") + '"'


def unit(root, python, data, sovra_data, plugin_id, encrypted, max_pages, recheck_limit):
    args = [python, "-m", "tracker", "--data", data, "--with-sovra", "--sovra-data",
            sovra_data, "--plugin-id", plugin_id, "run", "--max-pages", max_pages,
            "--recheck-limit", recheck_limit]
    return "\n".join([
        "[Unit]",
        "Description=Sovra housing listing scanner",
        "[Service]",
        "Type=simple",
        "WorkingDirectory=" + specifiers(root),
        "LoadCredentialEncrypted=" + specifiers(CREDENTIAL + ":" + str(encrypted)),
        "ExecStart=" + " ".join(quoted(arg) for arg in args),
        "Restart=on-failure",
        "RestartSec=10min",
        "NoNewPrivileges=yes",
        "UMask=0077",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def install(data, sovra_data, plugin_id, max_pages, recheck_limit, replace_key=False):
    if not sys.platform.startswith("linux"):
        raise ValueError("Install-service requires Linux with a systemd user session.")
    if not (sovra_data / "plugins").is_dir():
        raise ValueError("Open the Homes plugin in Sovra before installing the scanner.")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    service_path = config / "systemd/user" / SERVICE
    encrypted = data / (CREDENTIAL + ".cred")
    root = Path(__file__).resolve().parent.parent
    contents = unit(root, Path(sys.executable), data, sovra_data, plugin_id, encrypted, max_pages, recheck_limit)
    for path in (service_path, encrypted):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("The scanner unit and encrypted key must be regular files.")
    if service_path.exists() and service_path.read_text() != contents:
        raise ValueError("A different scanner service is installed. Disable and move its unit before changing settings.")
    if replace_key or not encrypted.is_file():
        supplied = os.environ.get("SOVRA_HOUSING_API_KEY") or getpass.getpass("RapidAPI key: ")
        Bayut(supplied, max_pages)
        data.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=data) as temporary:
            output = Path(temporary) / "key.cred"
            subprocess.run(
                ["systemd-creds", "encrypt", "--user", "--name=" + CREDENTIAL, "-", str(output)],
                input=supplied.encode(), check=True,
            )
            output.replace(encrypted)
    if not service_path.exists():
        service_path.parent.mkdir(parents=True, exist_ok=True)
        with service_path.open("x") as stream:
            stream.write(contents)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    if replace_key:
        subprocess.run(["systemctl", "--user", "enable", SERVICE], check=True)
        subprocess.run(["systemctl", "--user", "restart", SERVICE], check=True)
    else:
        subprocess.run(["systemctl", "--user", "enable", "--now", SERVICE], check=True)
    print("Daily housing scanner started. Leave the user session active for background scans.")
