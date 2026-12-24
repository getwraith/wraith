FROM alpine:3.20
RUN apk add --no-cache postgresql16 postgresql16-client
ENV PGDATA=/var/lib/postgresql/data
COPY entrypoint.sh /usr/local/bin/wraith-postgres
RUN chmod +x /usr/local/bin/wraith-postgres && mkdir -p "$PGDATA" /run/postgresql && chown -R postgres:postgres /var/lib/postgresql /run/postgresql
USER postgres
EXPOSE 5432
ENTRYPOINT ["/usr/local/bin/wraith-postgres"]
