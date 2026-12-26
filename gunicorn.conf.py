"""Production WSGI server. TLS and client-IP forwarding are handled by the trusted ingress."""
import os

bind = f"0.0.0.0:{int(os.environ.get('PORT', '5001'))}"
workers = int(os.environ.get("WEB_CONCURRENCY", "1"))
worker_class = "gthread"
threads = int(os.environ.get("WEB_THREADS", "4"))
timeout = 40
graceful_timeout = 30
keepalive = 5
preload_app = False
# Do not log IP addresses, paths, queries, headers, cookies or request bodies.
accesslog = "-"
access_log_format = "%(t)s %(m)s %(s)s %(L)s"
errorlog = "-"
capture_output = True
