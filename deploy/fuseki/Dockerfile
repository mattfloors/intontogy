# Apache Jena Fuseki, built from the official release so the version and checksum are pinned.
FROM eclipse-temurin:21-jre

ARG JENA_VERSION=6.2.0
ARG JENA_SHA512=ba65f5867d2d4741b2ed9e2af5a0d4fbb447909894ab2a0c6bc4dac8997f4fe339c87b13c48d45d054977769f0f8bf763ea346b1f7792d5cdc458041bd43a132

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/* \
 && curl -fsSL "https://archive.apache.org/dist/jena/binaries/apache-jena-fuseki-${JENA_VERSION}.tar.gz" -o /tmp/fuseki.tgz \
 && echo "${JENA_SHA512}  /tmp/fuseki.tgz" | sha512sum -c - \
 && tar -xzf /tmp/fuseki.tgz -C /opt \
 && ln -s "/opt/apache-jena-fuseki-${JENA_VERSION}" /opt/fuseki \
 && rm /tmp/fuseki.tgz \
 && useradd --system --home /fuseki --shell /usr/sbin/nologin fuseki \
 && mkdir -p /fuseki/databases \
 && chown -R fuseki:fuseki /fuseki

COPY --chown=fuseki:fuseki config.ttl /fuseki/config.ttl

USER fuseki
WORKDIR /fuseki
VOLUME /fuseki/databases
EXPOSE 3030

HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD curl -fs http://localhost:3030/$/ping || exit 1

ENTRYPOINT ["/opt/fuseki/fuseki-server", "--config=/fuseki/config.ttl"]
