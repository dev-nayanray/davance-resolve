FROM node:22-alpine

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

# next.config.ts resolves the /api rewrite destination during `next build`,
# so BACKEND_URL must exist before the build. Setting it only at runtime
# leaves "http://localhost:8000" baked into the image.
ARG BACKEND_URL=http://backend:8000
ENV BACKEND_URL=${BACKEND_URL}

COPY . .
RUN npm run build

EXPOSE 3000
CMD ["npm", "start"]
