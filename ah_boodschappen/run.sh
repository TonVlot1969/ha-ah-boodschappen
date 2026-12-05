#!/usr/bin/with-contenv bashio
# Bewaarde gegevens (AH-login, instellingen, recepthistorie) staan in /data,
# dat blijft bewaard bij updates en herstarts. Niets daarvan staat in deze repo.
[ -f /data/config.json ] || cp /opt/ah/config.default.json /data/config.json
export AH_DATA_DIR=/data
export AH_CONFIG_FILE=/data/config.json
export AH_PORT=8099
bashio::log.info "AH Boodschappen start op poort 8099 (alleen via Home Assistant)"
cd /opt/ah
exec python3 -u -m app.server
