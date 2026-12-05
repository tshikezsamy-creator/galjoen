l# 49 and newer publish Apple Silicon wheels only. On an Intel Mac, pip
# then tries to compile cryptography and fails without OpenSSL. 48.x still
# ships a universal2 wheel, which installs with no compiler.
cryptography>=42.0.0,<49
