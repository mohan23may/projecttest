FROM node:22-slim
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm install
COPY . .
# The browser calls the API directly, so this is the API address as seen from the browser.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
# mock: development sign-in (AUTH_MODE=mock API). oidc: behind oauth2-proxy, single sign-on (set NEXT_PUBLIC_API_URL to
# an empty string so the console calls the API on its own origin).
ARG NEXT_PUBLIC_AUTH_MODE=mock
ENV NEXT_PUBLIC_AUTH_MODE=$NEXT_PUBLIC_AUTH_MODE
ARG NEXT_PUBLIC_SIGN_OUT_URL=
ENV NEXT_PUBLIC_SIGN_OUT_URL=$NEXT_PUBLIC_SIGN_OUT_URL
RUN npm run build
EXPOSE 3000
CMD ["npm", "start"]
