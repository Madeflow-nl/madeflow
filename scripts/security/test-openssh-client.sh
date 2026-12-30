#!/bin/sh
# Alleen in de wegwerp-teststage, met --network=none. Geen echte backupgegevens.
set -eu
test -d /build/source/debian/build-deb
test "$(id -u)" = 0
test "$(dpkg-query -W -f='${Version}' openssh-client)" = '1:10.0p1-7+deb13u4+madeflow1'
probe_dir=$(mktemp -d /root/madeflow-ssh.XXXXXX)
server_pid=''
cleanup() {
    if [ -n "$server_pid" ]; then kill "$server_pid" 2>/dev/null || true; fi
    rm -rf "$probe_dir"
}
trap cleanup EXIT HUP INT TERM
ssh-keygen -q -t ed25519 -N '' -f "$probe_dir/host"
ssh-keygen -q -t ed25519 -N '' -f "$probe_dir/client"
ssh-keygen -q -t rsa -b 3072 -N '' -f "$probe_dir/rsa"
cat "$probe_dir/client.pub" "$probe_dir/rsa.pub" > "$probe_dir/authorized_keys"
chmod 600 "$probe_dir/authorized_keys"
{ printf '[127.0.0.1]:2222 '; cat "$probe_dir/host.pub"; } > "$probe_dir/known_hosts"
cat > "$probe_dir/sshd_config" <<EOF
ListenAddress 127.0.0.1
Port 2222
HostKey $probe_dir/host
PidFile $probe_dir/sshd.pid
AuthorizedKeysFile $probe_dir/authorized_keys
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
UsePAM yes
Subsystem sftp internal-sftp
EOF
cat > "$probe_dir/ssh_config" <<EOF
Host probe
    HostName 127.0.0.1
    Port 2222
    User root
    IdentityFile $probe_dir/client
    IdentitiesOnly yes
    BatchMode yes
    StrictHostKeyChecking yes
    UpdateHostKeys no
    UserKnownHostsFile $probe_dir/known_hosts
    GlobalKnownHostsFile /dev/null
EOF
mkdir -p /run/sshd
/usr/sbin/sshd -D -e -f "$probe_dir/sshd_config" > "$probe_dir/server.log" 2>&1 &
server_pid=$!
attempt=0
until ssh -F "$probe_dir/ssh_config" probe true 2>/dev/null; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 20 ]; then cat "$probe_dir/server.log"; exit 1; fi
    sleep 0.1
done
sed "s|IdentityFile $probe_dir/client|IdentityFile $probe_dir/rsa|" \
    "$probe_dir/ssh_config" > "$probe_dir/rsa_config"
ssh -F "$probe_dir/rsa_config" probe true
ssh -G -F "$probe_dir/ssh_config" -o GSSAPIKeyExchange=yes -o GSSAPIAuthentication=yes \
    probe > "$probe_dir/effective_config"
grep -q '^gssapikeyexchange yes$' "$probe_dir/effective_config"
grep -q '^gssapiauthentication yes$' "$probe_dir/effective_config"
ssh -F "$probe_dir/ssh_config" probe df -k / > "$probe_dir/df.txt"
dd if=/dev/urandom of="$probe_dir/plain" bs=1024 count=512 status=none
ssh -vv -F "$probe_dir/ssh_config" -o RekeyLimit=16K probe "cat $probe_dir/plain" \
    > "$probe_dir/rekey-copy" 2> "$probe_dir/rekey.log"
cmp "$probe_dir/plain" "$probe_dir/rekey-copy"
test "$(grep -c 'SSH2_MSG_NEWKEYS received' "$probe_dir/rekey.log")" -gt 1
age-keygen -o "$probe_dir/age.key" 2>/dev/null
age -r "$(age-keygen -y "$probe_dir/age.key")" -o "$probe_dir/encrypted" "$probe_dir/plain"
age -d -i "$probe_dir/age.key" -o "$probe_dir/local-copy" "$probe_dir/encrypted"
cmp "$probe_dir/plain" "$probe_dir/local-copy"
rsync -az -e "ssh -F $probe_dir/ssh_config" "$probe_dir/encrypted" "probe:$probe_dir/remote"
rsync -az -e "ssh -F $probe_dir/ssh_config" "probe:$probe_dir/remote" "$probe_dir/returned"
cmp "$probe_dir/encrypted" "$probe_dir/returned"
age -d -i "$probe_dir/age.key" -o "$probe_dir/decrypted" "$probe_dir/returned"
cmp "$probe_dir/plain" "$probe_dir/decrypted"
scp -F "$probe_dir/ssh_config" "$probe_dir/plain" "probe:$probe_dir/scp-copy"
cmp "$probe_dir/plain" "$probe_dir/scp-copy"
{ printf '[127.0.0.1]:2222 '; cat "$probe_dir/client.pub"; } > "$probe_dir/wrong_hosts"
if ssh -F "$probe_dir/ssh_config" -o "UserKnownHostsFile=$probe_dir/wrong_hosts" \
    probe true > /dev/null 2> "$probe_dir/rejected.log"; then
    echo 'FAIL: verkeerde hostkey geaccepteerd'; exit 1
fi
grep -q 'Host key verification failed' "$probe_dir/rejected.log"
echo 'PASS: Ed25519/RSA, df, echte rekey, age/rsync retour, scp/sftp, verkeerde hostkey geweigerd'
