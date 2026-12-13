FROM node:24-alpine
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package*.json ./
RUN npm ci
COPY app ./app
RUN npm run build
USER node
CMD ["npm", "start"]
