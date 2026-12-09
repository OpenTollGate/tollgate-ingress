# Pinned native Cashu wallet runtime.
#
# The workstation's Python 3.14 cannot build coincurve, so the control plane
# runs the `cashu` library in this Python 3.12 image instead.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# cashu 0.16.5 is the newest release whose dependency set builds cleanly here;
# marshmallow 4 breaks environs in that release, so pin below 4.
RUN pip install --no-cache-dir "cashu==0.16.5" "marshmallow<4"

RUN useradd --system --uid 10001 --no-create-home wallet
COPY wallet.py /wallet.py
COPY redeem.py /redeem.py
USER wallet
ENTRYPOINT ["python3", "/wallet.py"]
