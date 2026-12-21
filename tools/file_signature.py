"""Standard one-shot Ed25519 for a disk-staged Store package.

Use OpenSSL's existing implementation over a read-only-in-practice file map.
The certificate and ARSG envelope are unchanged. The message is not copied
into a Python byte buffer, and Ed25519ph is deliberately not substituted.
"""
import ctypes as C
from ctypes.util import find_library
from functools import lru_cache
import mmap


@lru_cache(maxsize=1)
def backend():
    name = find_library("crypto")
    if not name:
        raise ValueError("Store package signing needs OpenSSL 3")
    lib = C.CDLL(name)

    def bind(name, result, *args):
        try:
            f = getattr(lib, name)
        except AttributeError as exc:
            raise ValueError("Store package signing needs OpenSSL 3") from exc
        f.restype, f.argtypes = result, args
        return f

    ptr, size = C.c_void_p, C.c_size_t
    return (
        bind("EVP_PKEY_new_raw_private_key_ex", ptr, ptr, C.c_char_p, C.c_char_p, C.c_char_p, size),
        bind("EVP_PKEY_free", None, ptr),
        bind("EVP_MD_CTX_new", ptr),
        bind("EVP_MD_CTX_free", None, ptr),
        bind("EVP_DigestSignInit", C.c_int, ptr, ptr, ptr, ptr, ptr),
        bind("EVP_DigestSign", C.c_int, ptr, ptr, C.POINTER(size), ptr, size),
    )


def sign_file(path, key):
    # Load the same key and derive its ID as the established Arclet signer.
    import arckeys

    seed, public = arckeys.load(key)
    new_key, free_key, new_ctx, free_ctx, init, sign = backend()
    signer = new_key(None, b"ED25519", None, seed, len(seed))
    if not signer:
        raise ValueError("OpenSSL refused the Store Ed25519 signing key")
    ctx = None
    try:
        ctx = new_ctx()
        if not ctx or init(ctx, None, None, None, signer) != 1:
            raise ValueError("OpenSSL could not initialize Store signing")
        signature = C.create_string_buffer(64)
        length = C.c_size_t(len(signature))
        with path.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_COPY) as payload:
            address = C.addressof(C.c_ubyte.from_buffer(payload))
            if sign(ctx, signature, C.byref(length), address, len(payload)) != 1 or length.value != len(signature):
                raise ValueError("OpenSSL could not sign the complete Store package")
        return b"ARSG" + public[:4] + signature.raw
    finally:
        if ctx:
            free_ctx(ctx)
        free_key(signer)
