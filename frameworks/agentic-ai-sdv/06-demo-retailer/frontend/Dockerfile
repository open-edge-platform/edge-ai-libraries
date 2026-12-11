# Stage 1: Build
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install
COPY . .
RUN npx ng build --configuration production

# Stage 2: Serve with nginx
FROM nginx:alpine
COPY --from=build /app/dist/pos-simulator/browser /usr/share/nginx/html
ENV FRONTEND_HOST_PORT=8088
COPY nginx.conf /etc/nginx/templates/default.conf.template
EXPOSE 8088
CMD ["nginx", "-g", "daemon off;"]
