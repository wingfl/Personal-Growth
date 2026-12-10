#!/bin/sh
# 443 安全组放行后执行一次：给 nginx 站点加 HTTPS 证书并验证。
# 用法：sudo sh /opt/growth/deploy/enable-https.sh 你的域名
set -e

DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
    echo "用法：sudo sh $0 你的域名" >&2
    exit 2
fi

echo "[1/4] 把域名写进 nginx 站点"
sed -i "s/server_name .*/server_name $DOMAIN;/" /etc/nginx/sites-available/growth
nginx -t
systemctl reload nginx

echo "[2/4] 申请证书（HTTP-01，需要 80 可达且域名已解析到本机）"
certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos \
    -m "admin@$DOMAIN" --redirect

echo "[3/4] 把外部地址写进应用（同源写保护要用）"
COMPOSE=/opt/growth/deploy/docker-compose.server.yml
if grep -q '^GROWTH_PUBLIC_ORIGIN' /opt/growth/deploy/.env 2>/dev/null; then
    sed -i "s|^GROWTH_PUBLIC_ORIGIN=.*|GROWTH_PUBLIC_ORIGIN=https://$DOMAIN|" /opt/growth/deploy/.env
else
    echo "GROWTH_PUBLIC_ORIGIN=https://$DOMAIN" >> /opt/growth/deploy/.env
fi
cd /opt/growth && docker compose -f deploy/docker-compose.server.yml up -d

echo "[4/4] 验证"
sleep 5
curl -s -o /dev/null -w "https 根路径（未登录应为 302 到 /login）：%{http_code}\n" "https://$DOMAIN/"
curl -s -o /dev/null -w "https 登录页（应为 200）：%{http_code}\n" "https://$DOMAIN/login"
curl -s -o /dev/null -w "http 是否 301 到 https：%{http_code}\n" "http://$DOMAIN/"

echo
echo "完成。证书续期由 certbot 的 systemd timer 自动处理：systemctl list-timers | grep certbot"
