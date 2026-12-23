"""解读模型凭据的对称加密。密钥优先取环境变量，否则在数据目录自动生成。"""

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class Vault:
    def __init__(self, root: Path):
        self.path = Path(root) / ".secret_key"

    def _fernet(self) -> Fernet:
        key = os.getenv("BENCHLEY_SECRET_KEY", "").strip()
        if not key:
            if not self.path.exists():
                try:
                    fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    pass
                else:
                    with os.fdopen(fd, "wb") as f:
                        f.write(Fernet.generate_key())
            key = self.path.read_text().strip()
        try:
            return Fernet(key)
        except ValueError:
            raise ValueError("加密密钥格式无效，请检查 BENCHLEY_SECRET_KEY 或数据目录中的密钥文件") from None

    def encrypt(self, text: str) -> bytes:
        return self._fernet().encrypt(text.encode())

    def decrypt(self, blob: bytes) -> str:
        try:
            return self._fernet().decrypt(blob).decode()
        except InvalidToken:
            raise ValueError("无法解密已保存的密钥（加密密钥已变更），请在设置中重新填写") from None
