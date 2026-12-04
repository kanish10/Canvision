FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY fleet-dashboard/package*.json ./
RUN npm ci
COPY fleet-dashboard/ ./
RUN npm run build

FROM nginx:1.28-alpine
COPY fleet-dashboard/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
