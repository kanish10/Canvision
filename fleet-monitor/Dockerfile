FROM golang:1.27.4-bookworm AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -o /fleet-monitor ./cmd/fleet-monitor

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 fleet && useradd --uid 10001 --gid 10001 --no-create-home fleet && mkdir /data && chown fleet:fleet /data
COPY --from=build /fleet-monitor /usr/local/bin/fleet-monitor
USER fleet
ENV HTTP_ADDR=:8090 STATE_FILE=/data/fleet.db
EXPOSE 8090
ENTRYPOINT ["/usr/local/bin/fleet-monitor"]
