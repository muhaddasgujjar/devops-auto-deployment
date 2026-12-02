# Release Lab end-to-end sample: a tiny static web server with one dynamic check endpoint.
FROM busybox:1.37.0
RUN mkdir -p /www/cgi-bin && printf 'ok\n' > /www/healthz && printf 'ok\n' > /www/readyz
COPY index.html /www/index.html
COPY check.cgi /www/cgi-bin/check
COPY start.sh /start.sh
RUN chmod 755 /www/cgi-bin/check
EXPOSE 8080
USER 65534:65534
CMD ["sh", "/start.sh"]
