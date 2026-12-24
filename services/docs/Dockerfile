FROM alpine:3.20 AS build
RUN apk add --no-cache nodejs npm
ENV NPM_CONFIG_FETCH_RETRIES=5 NPM_CONFIG_FETCH_RETRY_MINTIMEOUT=20000 NPM_CONFIG_FETCH_RETRY_MAXTIMEOUT=120000
WORKDIR /app/site
COPY services/docs/site/package*.json ./
RUN npm ci --no-audit --no-fund
COPY services/docs/content /app/content
COPY services/docs/site/ ./
RUN npm run build

FROM alpine:3.20
RUN apk add --no-cache nginx
COPY --from=build /app/site/build /usr/share/nginx/html
COPY services/docs/nginx.conf /etc/nginx/http.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
