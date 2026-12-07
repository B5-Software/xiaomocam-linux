#!/bin/bash
# /usr/local/sbin/xiaomo-ap.sh
# Manages concurrent MTK p2p0 AP + DHCP (dnsmasq) + NAT forwarding to wlan0
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

AP_CONF="/sdcard/ap.conf"
HOSTAPD_CONF="/etc/hostapd/xiaomo-ap.conf"
DNSMASQ_PID="/run/xiaomo-dnsmasq.pid"
AP_IP="192.168.50.1"
AP_NET="192.168.50.0/24"

# Ensure default /sdcard/ap.conf
if [ ! -f "$AP_CONF" ]; then
    mkdir -p /sdcard
    cat << 'EOF' > "$AP_CONF"
# XiaomoCamera Concurrent AP + NAT Configuration
AP_ENABLED=1
AP_SSID=Xiaomo-AP
AP_PSK=xiaomo1234
AP_CHANNEL=6
NAT_ENABLED=1
EOF
fi

# Read config (CRLF-safe)
get_cfg() {
    grep -E "^$1=" "$AP_CONF" 2>/dev/null | head -n 1 | cut -d'=' -f2- | tr -d '\r'
}

AP_ENABLED=$(get_cfg AP_ENABLED); [ -z "$AP_ENABLED" ] && AP_ENABLED=1
AP_SSID=$(get_cfg AP_SSID); [ -z "$AP_SSID" ] && AP_SSID="Xiaomo-AP"
AP_PSK=$(get_cfg AP_PSK); [ -z "$AP_PSK" ] && AP_PSK="xiaomo1234"
AP_CHANNEL=$(get_cfg AP_CHANNEL); [ -z "$AP_CHANNEL" ] && AP_CHANNEL=6
NAT_ENABLED=$(get_cfg NAT_ENABLED); [ -z "$NAT_ENABLED" ] && NAT_ENABLED=1

# Prefer iptables-legacy on Linux 3.18
IPT="iptables-legacy"
command -v "$IPT" >/dev/null 2>&1 || IPT="/system/bin/iptables"

apply_nat() {
    if [ "$NAT_ENABLED" = "1" ]; then
        echo 1 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true
        "$IPT" -t nat -F POSTROUTING 2>/dev/null || true
        "$IPT" -t nat -A POSTROUTING -s "$AP_NET" -o wlan0 -j MASQUERADE 2>/dev/null || true
        "$IPT" -F FORWARD 2>/dev/null || true
        "$IPT" -A FORWARD -i p2p0 -o wlan0 -j ACCEPT 2>/dev/null || true
        "$IPT" -A FORWARD -i wlan0 -o p2p0 -j ACCEPT 2>/dev/null || true
    else
        echo 0 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true
        "$IPT" -t nat -F POSTROUTING 2>/dev/null || true
    fi
}

stop_ap() {
    pkill hostapd 2>/dev/null || true
    if [ -f "$DNSMASQ_PID" ]; then
        kill "$(cat "$DNSMASQ_PID")" 2>/dev/null || true
        rm -f "$DNSMASQ_PID"
    fi
    pkill -f "dnsmasq.*p2p0" 2>/dev/null || true
    sleep 1
    ip addr flush dev p2p0 2>/dev/null || true
    ip link set p2p0 down 2>/dev/null || true
    echo "AP stopped."
}

start_ap() {
    if [ "$AP_ENABLED" != "1" ] && [ "$1" != "force" ]; then
        echo "AP_ENABLED=0 in $AP_CONF; skipping AP start."
        return 0
    fi
    stop_ap >/dev/null 2>&1

    # Ensure MTK concurrent p2p0 interface exists alongside wlan0
    if [ ! -d /sys/class/net/p2p0 ] && [ -e /dev/wmtWifi ]; then
        echo P > /dev/wmtWifi 2>/dev/null || true
        sleep 1
    fi
    if [ ! -d /sys/class/net/p2p0 ]; then
        echo "ERROR: p2p0 interface not available!"
        return 1
    fi

    # Channel selection: if AP_CHANNEL=auto (or STA connected on 2.4GHz), match wlan0 channel for single-RF stability
    STA_CH=$(iw dev wlan0 info 2>/dev/null | awk '/channel /{print $2}' | head -n 1)
    if [ "$AP_CHANNEL" = "auto" ] || [ -z "$AP_CHANNEL" ]; then
        if [ -n "$STA_CH" ] && [ "$STA_CH" -ge 1 ] 2>/dev/null && [ "$STA_CH" -le 13 ] 2>/dev/null; then
            USE_CH="$STA_CH"
        else
            USE_CH="6"
        fi
    else
        if [ -n "$STA_CH" ] && [ "$STA_CH" -ge 1 ] 2>/dev/null && [ "$STA_CH" -le 13 ] 2>/dev/null; then
            USE_CH="$STA_CH"
        else
            USE_CH="$AP_CHANNEL"
        fi
    fi

    mkdir -p /etc/hostapd /var/lib/misc
    if [ ${#AP_PSK} -ge 8 ]; then
        cat << EOF > "$HOSTAPD_CONF"
interface=p2p0
driver=nl80211
ssid=$AP_SSID
hw_mode=g
channel=$USE_CH
ieee80211n=1
wpa=2
wpa_passphrase=$AP_PSK
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
EOF
    else
        cat << EOF > "$HOSTAPD_CONF"
interface=p2p0
driver=nl80211
ssid=$AP_SSID
hw_mode=g
channel=$USE_CH
ieee80211n=1
EOF
    fi

    ip addr flush dev p2p0 2>/dev/null || true
    ip addr add "${AP_IP}/24" dev p2p0
    ip link set p2p0 up
    hostapd -B "$HOSTAPD_CONF" </dev/null >/dev/null 2>&1
    sleep 1
    apply_nat

    # Start lightweight DHCP + DNS forwarder on p2p0
    dnsmasq \
        --interface=p2p0 \
        --bind-interfaces \
        --listen-address="$AP_IP" \
        --dhcp-range=192.168.50.10,192.168.50.100,12h \
        --dhcp-option=3,"$AP_IP" \
        --dhcp-option=6,"$AP_IP",223.5.5.5 \
        --dhcp-leasefile=/var/lib/misc/xiaomo-ap.leases \
        --pid-file="$DNSMASQ_PID" \
        --no-hosts \
        --server=223.5.5.5 \
        --server=114.114.114.114 </dev/null >/dev/null 2>&1

    echo "Concurrent AP '$AP_SSID' UP on p2p0 ($AP_IP/24, NAT=$NAT_ENABLED)"
}

case "$1" in
    start)   start_ap force ;;
    autostart) start_ap ;;
    stop)    stop_ap ;;
    restart) start_ap force ;;
    nat)     apply_nat; echo "NAT rules refreshed (NAT_ENABLED=$NAT_ENABLED)" ;;
    status)
        if pgrep -f "hostapd.*xiaomo-ap.conf" >/dev/null 2>&1; then
            echo "AP: RUNNING (SSID=$AP_SSID, IP=$AP_IP, ch=$AP_CHANNEL, NAT=$NAT_ENABLED)"
            [ -f /var/lib/misc/xiaomo-ap.leases ] && cat /var/lib/misc/xiaomo-ap.leases
        else
            echo "AP: STOPPED"
        fi
        ;;
    *) echo "Usage: $0 {start|stop|restart|autostart|nat|status}" ;;
esac
