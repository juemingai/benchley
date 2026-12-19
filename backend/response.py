"""在 HTTPX 自动解压之前限制上游响应的解压后字节数。"""

import zlib
from collections.abc import Iterator

import httpx

_DECODE_CHUNK_BYTES = 64 * 1024


class ResponseTooLarge(ValueError):
    pass


def iter_response_bytes(response: httpx.Response, limit: int) -> Iterator[bytes]:
    encoding = response.headers.get("content-encoding", "identity").lower().strip()
    if encoding not in {"identity", "gzip", "deflate"}:
        raise ValueError("不支持上游返回的压缩编码或多层压缩")

    # 自定义传输可能直接返回已读取、已解码的 Response。
    if response.is_stream_consumed:
        chunks = (response.content,)
        encoding = "identity"
    else:
        chunks = response.iter_raw()

    remaining = limit
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    prefix = b""
    for chunk in chunks:
        if encoding == "deflate" and decoder is None:
            # 部分上游发送不含 zlib 头的原始 deflate。头本身也可能跨块。
            chunk = prefix + chunk
            if len(chunk) < 2:
                prefix = chunk
                continue
            wrapped = chunk[0] & 15 == 8 and int.from_bytes(chunk[:2], "big") % 31 == 0
            decoder = zlib.decompressobj(zlib.MAX_WBITS if wrapped else -zlib.MAX_WBITS)
        while True:
            if decoder is None:
                data = chunk
            else:
                # max_length=0 会取消限制。多读一个字节以区分刚好达标和超限。
                try:
                    data = decoder.decompress(chunk, min(remaining + 1, _DECODE_CHUNK_BYTES))
                except zlib.error:
                    raise ValueError("上游压缩响应无效") from None
                if decoder.unused_data:
                    raise ValueError("上游压缩响应含多余数据")
            if len(data) > remaining:
                if remaining:
                    yield data[:remaining]
                raise ResponseTooLarge(f"上游响应超过 {limit} 字节，仅保留已接收部分")
            if data:
                remaining -= len(data)
                yield data
            if decoder is None or decoder.eof:
                break
            chunk = decoder.unconsumed_tail
            # 输出块恰好写满时，原始 deflate 可能仍有待输出的字节，即使输入已用完。
            if not chunk and len(data) < _DECODE_CHUNK_BYTES:
                break
    if encoding != "identity" and (decoder is None or not decoder.eof):
        raise ValueError("上游压缩响应不完整")
