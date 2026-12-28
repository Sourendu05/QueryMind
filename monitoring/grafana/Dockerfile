FROM grafana/grafana:13.4.1
COPY provisioning /etc/grafana/provisioning
COPY connections-and-locks.json /etc/grafana/dashboards/
COPY start.sh /start.sh
ENTRYPOINT ["sh", "/start.sh"]
