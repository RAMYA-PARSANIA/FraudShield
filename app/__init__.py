import os

# Scoring is one small transaction at a time; spreading it over every core
# costs more in thread start-up than the work itself.
os.environ.setdefault("OMP_NUM_THREADS", "1")
