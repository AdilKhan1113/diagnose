#!/bin/sh
# BusyBox udhcpc event script for the Fault Lab client.
#
# The address is added with valid_lft = the lease time, so it shows as "dynamic" in `ip -j addr`,
# exactly as NetworkManager and systemd-networkd do. That is how Diagnose tells DHCP from static on Linux.

mask2prefix() {
  # 255.255.255.0 -> 24
  echo "$1" | awk -F. '{ n = 0; for (i = 1; i <= 4; i++) { o = $i; while (o > 0) { n += o % 2; o = int(o / 2) } } print n }'
}

case "$1" in
  deconfig)
    ip -4 addr flush dev "$interface"
    ip link set "$interface" up
    ;;
  bound|renew)
    prefix=${mask:-$(mask2prefix "$subnet")}
    lease=${lease:-3600}
    ip -4 addr flush dev "$interface"
    ip addr add "$ip/$prefix" dev "$interface" valid_lft "$lease" preferred_lft "$lease"
    for r in $router; do
      ip route replace default via "$r" dev "$interface"
      break
    done
    : > /etc/resolv.conf
    for d in $dns; do
      echo "nameserver $d" >> /etc/resolv.conf
    done
    ;;
esac
exit 0
