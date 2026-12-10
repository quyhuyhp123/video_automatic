"""Video Auto Studio: video AI ngẫu nhiên 2D, 3D và người que."""
# Mạng công ty thường kiểm tra HTTPS bằng chứng chỉ riêng (cài trong Windows).
# truststore cho Python dùng kho chứng chỉ của Windows, giống trình duyệt.
try:
    import truststore

    truststore.inject_into_ssl()
except Exception:  # không có truststore thì dùng mặc định
    pass
