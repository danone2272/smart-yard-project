"""Запуск сайта для телефонов в той же Wi-Fi сети: python serve.py"""
import socket
from app import create_app

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try: s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]
except OSError: ip = "127.0.0.1"
finally: s.close()
print(f"Откройте на телефоне: http://{ip}:5000/download")
create_app().run(host="0.0.0.0", port=5000, threaded=True)
