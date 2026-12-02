# Release Lab end-to-end sample: a tiny static web server.
FROM busybox:1.37.0
RUN mkdir -p /www && printf 'ok\n' > /www/healthz && printf 'ok\n' > /www/readyz
COPY index.html /www/index.html
COPY start.sh /start.sh
EXPOSE 8080
USER 65534:65534
CMD ["sh", "/start.sh"]
