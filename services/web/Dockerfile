FROM alpine:3.20 AS build
RUN apk add --no-cache nodejs npm
WORKDIR /web
COPY services/web/package.json services/web/package-lock.json ./
RUN npm ci
COPY services/web/ ./
ARG WRAITH_API_INTERNAL_URL=http://api:8000
ARG WRAITH_DOCS_PUBLIC_URL=https://getwraith.github.io/wraith-website
ENV WRAITH_API_INTERNAL_URL=$WRAITH_API_INTERNAL_URL WRAITH_DOCS_PUBLIC_URL=$WRAITH_DOCS_PUBLIC_URL
RUN npm run build

FROM alpine:3.20
RUN apk add --no-cache nodejs
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build /web/.next/standalone ./
COPY --from=build /web/.next/static ./.next/static
COPY --from=build /web/public ./public
EXPOSE 3000
CMD ["node", "server.js"]
