"""Sauransoft update signing tool (developer only; not part of the program).

Commands:
  keygen  --out DIR
      Create the Ed25519 update-signing key. The secret key is written to DIR (outside the
      project) and readable only by the current Windows user. Prints the public key to put
      into uniload_core/trust_keys.py.
  sign    --key PEM --installer EXE --version X.Y.Z --url URL [--notes NOTES.json] --out DIR
      Write DIR/manifest.json and DIR/manifest.json.sig for the update site. The manifest names
      the installer's URL, size and SHA-256 and is signed with the secret key.
  verify  --dir DIR
      Check a signed manifest with the public key built into the program.

Notes file: {"ru": "...", "kk": "...", "en": "..."} — what is new, shown before installing.
Keep a backup of the secret key on removable media: without it, installed copies cannot be
sent updates (they accept only manifests signed with this key).
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os

# Runs icacls with fixed arguments to protect the key file
import subprocess  # nosec B404
import sys
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from Cryptodome.PublicKey import ECC  # noqa: E402
from Cryptodome.Signature import eddsa  # noqa: E402

from uniload_core.app_update import (  # noqa: E402
    MANIFEST_NAME,
    SIGNATURE_NAME,
    build_manifest,
    parse_signed_manifest,
)
from uniload_core.security import compute_file_sha256  # noqa: E402
from uniload_core.trust_keys import SAURANSOFT_UPDATE_KEY  # noqa: E402

KEY_FILE_NAME = "uniload-update-ed25519.pem"


def _restrict_to_current_user(path: Path) -> None:
    """Remove inherited permissions so only the current user can read the key."""
    if sys.platform != "win32":
        path.chmod(0o600)
        return
    user = os.environ.get("USERNAME", "")
    if not user:
        return
    # Fixed system tool, no shell
    subprocess.run(  # nosec B603 B607
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def cmd_keygen(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    key_path = out_dir / KEY_FILE_NAME
    if key_path.exists():
        print(f"[ОШИБКА] Ключ уже существует: {key_path}. Старый ключ не перезаписывается.")
        return 1
    key = ECC.generate(curve="Ed25519")
    passphrase = os.environ.get("SAURANSOFT_KEY_PASSPHRASE")
    if passphrase:
        pem = key.export_key(
            format="PEM",
            passphrase=passphrase,
            protection="PBKDF2WithHMAC-SHA512AndAES256-CBC",
            prot_params={"iteration_count": 600_000},
        )
    else:
        pem = key.export_key(format="PEM")
    key_path.write_text(pem, encoding="ascii")
    _restrict_to_current_user(key_path)
    public_raw = key.public_key().export_key(format="raw")
    print(f"Секретный ключ: {key_path}")
    print(f"Открытый ключ (hex): {public_raw.hex()}")
    return 0


def _load_key(path: Path) -> ECC.EccKey:
    text = path.read_text(encoding="ascii")
    if "ENCRYPTED" in text:
        passphrase = os.environ.get("SAURANSOFT_KEY_PASSPHRASE") or getpass.getpass(
            "Пароль ключа: "
        )
        return ECC.import_key(text, passphrase=passphrase)
    return ECC.import_key(text)


def cmd_sign(args: argparse.Namespace) -> int:
    installer: Path = args.installer
    if f"_v{args.version}_" not in installer.name:
        # A manifest that promises a newer version than it installs would offer it forever
        print(
            f"[ОШИБКА] Имя установщика {installer.name} не содержит версию {args.version}. "
            "Подпись не создана."
        )
        return 1
    notes: dict[str, str] = {}
    if args.notes is not None:
        notes = json.loads(args.notes.read_text(encoding="utf-8"))
    manifest = build_manifest(
        version=args.version,
        installer_url=args.url,
        installer_sha256=compute_file_sha256(installer).lower(),
        installer_size=installer.stat().st_size,
        notes=notes,
        published=datetime.now(UTC).replace(microsecond=0).isoformat(),
    )
    key = _load_key(args.key)
    signature = eddsa.new(key, "rfc8032").sign(manifest)
    public_raw = key.public_key().export_key(format="raw")
    # Self-check with this key's public half, exactly as the program will check it
    info = parse_signed_manifest(manifest, base64.b64encode(signature), public_raw)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / MANIFEST_NAME).write_bytes(manifest)
    (args.out / SIGNATURE_NAME).write_bytes(base64.b64encode(signature) + b"\n")
    print(f"Подписан манифест версии {info.version}: {args.out / MANIFEST_NAME}")
    if public_raw != SAURANSOFT_UPDATE_KEY:
        print(
            "[ВНИМАНИЕ] Этот ключ не совпадает с ключом в uniload_core/trust_keys.py: "
            "установленные копии программы такой манифест не примут."
        )
    return 0


def cmd_verify(directory: Path) -> int:
    info = parse_signed_manifest(
        (directory / MANIFEST_NAME).read_bytes(), (directory / SIGNATURE_NAME).read_bytes()
    )
    print(f"Подпись верна. Версия {info.version}, {info.installer_size} байт, {info.installer_url}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Подпись обновлений UniLoad Pro (Саурансофт).")
    sub = parser.add_subparsers(dest="command", required=True)
    keygen = sub.add_parser("keygen", help="Создать ключ подписи")
    keygen.add_argument("--out", type=Path, required=True)
    sign = sub.add_parser("sign", help="Подписать манифест обновления")
    sign.add_argument("--key", type=Path, required=True)
    sign.add_argument("--installer", type=Path, required=True)
    sign.add_argument("--version", required=True)
    sign.add_argument("--url", required=True)
    sign.add_argument("--notes", type=Path)
    sign.add_argument("--out", type=Path, required=True)
    verify = sub.add_parser("verify", help="Проверить подписанный манифест")
    verify.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "keygen":
        return cmd_keygen(args.out)
    if args.command == "sign":
        return cmd_sign(args)
    return cmd_verify(args.dir)


if __name__ == "__main__":
    raise SystemExit(main())
