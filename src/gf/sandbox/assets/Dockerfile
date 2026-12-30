FROM mcr.microsoft.com/playwright/python:v1.58.0-noble@sha256:678457c4c323b981d8b4befc57b95366bb1bb6aa30057b1269f6b171e8d9975a
USER root
RUN apt-get update && apt-get install -y --no-install-recommends fluxbox x11vnc novnc websockify x11-utils fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/requirements.txt
RUN python -m venv --without-pip /opt/venv && pip --python /opt/venv/bin/python install --no-cache-dir -r /opt/requirements.txt playwright==1.58.0 hatchling
COPY package /opt/gf
RUN pip --python /opt/venv/bin/python install --no-deps --no-build-isolation /opt/gf
COPY entrypoint.sh /opt/entrypoint.sh
RUN chmod 755 /opt/entrypoint.sh && mkdir -p /gf-state/config/gf /gf-state/state/gf /gf-state/cache/gf && chown -R pwuser:pwuser /gf-state && chmod 700 /gf-state
USER pwuser
ENV HOME=/home/pwuser PATH=/opt/venv/bin:$PATH DISPLAY=:1 GOOFISH_DESKTOP_SANDBOX=1 GOOFISH_HEADLESS=0 GOOFISH_NO_CHROME_BOOTSTRAP=1 XDG_CONFIG_HOME=/gf-state/config XDG_STATE_HOME=/gf-state/state XDG_CACHE_HOME=/gf-state/cache
WORKDIR /home/pwuser
ENTRYPOINT ["/opt/entrypoint.sh"]
