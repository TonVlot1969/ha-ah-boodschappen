FROM ghcr.io/home-assistant/base:latest

RUN apk add --no-cache python3

WORKDIR /opt/ah
COPY app /opt/ah/app
COPY config.default.json /opt/ah/config.default.json
COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
