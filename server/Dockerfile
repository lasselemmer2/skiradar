# MetaSnow-Freunde-Dienst – keine Fremdpakete, nur Node (http, crypto, node:sqlite)
FROM node:24-alpine
WORKDIR /app
COPY index.mjs .
ENV NODE_ENV=production DATA_DIR=/data PORT=8787 NODE_OPTIONS=--max-old-space-size=128
USER node
EXPOSE 8787
HEALTHCHECK --interval=60s --timeout=5s CMD wget -qO- http://127.0.0.1:8787/v1/health || exit 1
CMD ["node", "--no-warnings", "index.mjs"]
