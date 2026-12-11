# Firewall

**Control Center → Firewall** manages ufw, the firewall of Omarchy.

- The page reads the rules from ufw's files, without a password: state, policy for other incoming
  connections, every rule with source, destination and comment.
- **Allow access**: Remote Desktop (3389/tcp), SSH (22/tcp) or another port or range (tcp, udp or
  both), from one address or network (empty = any computer), optionally to one address of this PC.
  Rules added here carry the comment `omarchy-enterprise: <service>`.
- The bin next to a rule deletes it by its exact specification (not by number). Deleting the rule of
  the service you are connected through may cut you off: the page asks first.
- **Turn on / Turn off the firewall**.

Each change asks for administrator authorization and runs `ufw` as root
(`omarchy-enterprise services-apply firewall allow|delete|enable|disable|status`). Rules with
application profiles are shown but are changed with `ufw` itself.

Example, Remote Desktop for the office network:

```
sudo omarchy-enterprise services-apply firewall allow --service rdp --from 192.0.2.0/24 --to 192.0.2.5
```
