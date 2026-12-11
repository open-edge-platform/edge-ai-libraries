# Build qmmd (Intel GPU metrics Prometheus daemon)
FROM rust:1-alpine3.20 AS build
RUN apk add --no-cache ca-certificates musl-dev pkgconfig eudev-dev
RUN cargo install --locked qmmd --root /usr/local

FROM alpine:3.20
RUN apk add --no-cache libgcc eudev-libs tini
COPY --from=build /usr/local/bin/qmmd /usr/local/bin/qmmd
ENV RUST_LOG=info
ENTRYPOINT ["/sbin/tini", "--"]
CMD ["qmmd", "-f", "-p", "9101", "-m", "1000"]
