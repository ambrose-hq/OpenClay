FROM node:24-alpine
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package*.json ./
RUN npm ci
COPY next.config.mjs ./
ENV OPENCLAY_API=http://api:8000
COPY app ./app
RUN npm run build
USER node
CMD ["npm", "start"]
