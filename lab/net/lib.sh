# Fault Lab topology, as bash functions. Sourced by run_lab.py and by each scenario's setup/teardown.
#
#   [diag-client] eth0 ── sw-c [diag-switch: br0] sw-r ── lan0 [diag-router] wan0 ── isp0 [diag-net]
#     DHCP client               a dumb switch              NAT, DHCP + DNS         "the internet":
#     runs Diagnose                                        (dnsmasq)               1.1.1.1, 8.8.8.8, DNS,
#                                                                                 HTTP/HTTPS servers
#
# The switch matters: without it, stopping the router's LAN interface would drop the client's carrier, and
# a dead router would look like an unplugged cable.

NS_C=diag-client
NS_S=diag-switch
NS_R=diag-router
NS_N=diag-net
LAB_DIR=${LAB_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
LAB_OUT=${LAB_OUT:-$LAB_DIR/out}
LAB_PY=${LAB_PY:-python3}

LAN_NET=192.168.50
ROUTER_LAN=$LAN_NET.1
ISP_DNS=198.51.100.53
CHECK_IP=203.0.113.10
SECURE_IP=203.0.113.11
SHOP_IP=203.0.113.12

cli() { ip netns exec "$NS_C" "$@"; }
rtr() { ip netns exec "$NS_R" "$@"; }
net() { ip netns exec "$NS_N" "$@"; }

_start() {  # _start <ns> <name> <command...>: run a service in the background, remember its pid
  local ns=$1 name=$2
  shift 2
  ip netns exec "$ns" "$@" > "$LAB_OUT/logs/$name.log" 2>&1 &
  echo $! > "$LAB_OUT/pids/$name.pid"
}

_stop() {  # _stop <name>
  local f="$LAB_OUT/pids/$1.pid"
  if [ -f "$f" ]; then
    local pid i
    pid=$(cat "$f")
    kill "$pid" 2>/dev/null || true
    for i in $(seq 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.05; done  # let it release its port
    rm -f "$f"
  fi
}

topology_down() {
  local f
  for f in "$LAB_OUT"/pids/*.pid; do
    [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null || true
    rm -f "$f"
  done
  for ns in $NS_C $NS_S $NS_R $NS_N; do
    ip netns pids "$ns" 2>/dev/null | xargs -r kill 2>/dev/null || true
    ip netns del "$ns" 2>/dev/null || true
  done
  rm -rf "/etc/netns/$NS_C"
}

topology_up() {
  mkdir -p "$LAB_OUT/pids" "$LAB_OUT/logs" "/etc/netns/$NS_C"
  : > "/etc/netns/$NS_C/resolv.conf"
  for ns in $NS_C $NS_S $NS_R $NS_N; do
    ip netns add "$ns"
    ip -n "$ns" link set lo up
  done

  # client <-> switch <-> router
  ip link add c-eth0 type veth peer name sw-c
  ip link set c-eth0 netns $NS_C
  ip -n $NS_C link set c-eth0 name eth0
  ip link set sw-c netns $NS_S
  ip link add r-lan0 type veth peer name sw-r
  ip link set r-lan0 netns $NS_R
  ip -n $NS_R link set r-lan0 name lan0
  ip link set sw-r netns $NS_S
  ip -n $NS_S link add br0 type bridge
  ip -n $NS_S link set sw-c master br0
  ip -n $NS_S link set sw-r master br0
  for l in br0 sw-c sw-r; do ip -n $NS_S link set "$l" up; done

  # router <-> internet
  ip link add r-wan0 type veth peer name n-isp0
  ip link set r-wan0 netns $NS_R
  ip -n $NS_R link set r-wan0 name wan0
  ip link set n-isp0 netns $NS_N
  ip -n $NS_N link set n-isp0 name isp0

  # router: LAN 192.168.50.1/24, WAN 100.64.0.2/30 (carrier-grade NAT space, like many ISPs), NAT
  ip -n $NS_R addr add $ROUTER_LAN/24 dev lan0
  ip -n $NS_R addr add 100.64.0.2/30 dev wan0
  ip -n $NS_R link set lan0 up
  ip -n $NS_R link set wan0 up
  ip -n $NS_R route add default via 100.64.0.1
  rtr sysctl -qw net.ipv4.ip_forward=1
  rtr iptables -t nat -A POSTROUTING -o wan0 -j MASQUERADE

  # the internet: one namespace that owns all the public addresses
  ip -n $NS_N addr add 100.64.0.1/30 dev isp0
  ip -n $NS_N link set isp0 up
  for a in 1.1.1.1 8.8.8.8 $ISP_DNS $CHECK_IP $SECURE_IP $SHOP_IP; do
    ip -n $NS_N addr add "$a/32" dev lo
  done

  ip -n $NS_C link set eth0 up

  # services. Each dnsmasq gets its own pid file: namespaces separate the network, not the filesystem, so two
  # started together would race for /var/run/dnsmasq.pid and one would exit.
  _start $NS_N dns-internet dnsmasq --pid-file="$LAB_OUT/dnsmasq-internet.run" --keep-in-foreground --conf-file=/dev/null --no-resolv --no-hosts \
    --user=root --bind-interfaces --listen-address=1.1.1.1 --listen-address=8.8.8.8 --listen-address=$ISP_DNS \
    --address=/check.lab.test/$CHECK_IP --address=/secure.lab.test/$SECURE_IP \
    --address=/shop.lab.test/$SHOP_IP --address=/portal.lab.test/$ROUTER_LAN
  _start $NS_N web-internet "$LAB_PY" "$LAB_DIR/services/internet.py" \
    --cert "$LAB_OUT/certs/server.pem" --key "$LAB_OUT/certs/server.key" \
    --bind "$CHECK_IP:80:check" --bind "$SECURE_IP:443:secure:tls" --bind "$SECURE_IP:80:secure" \
    --bind "$SHOP_IP:443:shop:tls" --bind "$SHOP_IP:80:shop"
  router_dhcp_start
  _wait_for_port $NS_N 1.1.1.1 53 udp
  _wait_for_port $NS_N $CHECK_IP 80 tcp
}

router_dhcp_start() {  # DHCP + DNS forwarder, like a home router
  _start $NS_R dnsmasq-router dnsmasq --pid-file="$LAB_OUT/dnsmasq-router.run" --keep-in-foreground --conf-file=/dev/null --no-resolv --no-hosts \
    --user=root --interface=lan0 --bind-interfaces --server=$ISP_DNS \
    --dhcp-range=$LAN_NET.100,$LAN_NET.150,255.255.255.0,1h --dhcp-option=3,$ROUTER_LAN \
    --dhcp-option=6,$ROUTER_LAN --dhcp-leasefile="$LAB_OUT/dnsmasq.leases" --dhcp-authoritative
  _wait_for_port $NS_R $ROUTER_LAN 53 udp
  _wait_for_port $NS_R "0.0.0.0%lan0" 67 udp
}

router_dhcp_stop() { _stop dnsmasq-router; }

router_dns_only() {  # the router keeps forwarding DNS but its DHCP service is gone
  router_dhcp_stop
  _start $NS_R dnsmasq-router dnsmasq --pid-file="$LAB_OUT/dnsmasq-router.run" --keep-in-foreground --conf-file=/dev/null --no-resolv --no-hosts \
    --user=root --interface=lan0 --bind-interfaces --server=$ISP_DNS
}

client_dhcp() {  # get a lease; returns non-zero if none was offered
  cli busybox udhcpc -i eth0 -n -q -t 6 -T 1 -s "$LAB_DIR/net/udhcpc.sh" > "$LAB_OUT/logs/udhcpc.log" 2>&1
}

_wait_for_port() {  # _wait_for_port <ns> <ip> <port> <tcp|udp>: up to 5 s
  # Capture ss first, then compare. `ss | grep -q` under pipefail reports failure even when it matches:
  # grep quits at the match, and ss dies of SIGPIPE writing the rest.
  local ns=$1 ip=$2 port=$3 proto=$4 i listening=""
  for i in $(seq 50); do
    listening=$(ip netns exec "$ns" ss -ln"${proto:0:1}")
    if [[ $listening == *"$ip:$port"* ]]; then return 0; fi
    sleep 0.1
  done
  {
    echo "timeout waiting for $ip:$port/$proto in $ns; listening sockets there:"
    echo "$listening"
    echo "--- last lines of the service logs"
    tail -n 5 "$LAB_OUT"/logs/*.log
  } >&2
  return 1
}
