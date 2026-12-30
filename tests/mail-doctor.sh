#!/bin/sh
# What state is Mail in, for sending by script? `just doctor`. It only looks: it runs no script
# in Mail, sends nothing, changes nothing, and prints numbers only. What the lines mean and what
# to do about each: docs/troubleshooting.md.
port=${1:-8025}
bad=0
say() { printf '%-8s %s\n' "$1" "$2"; }

# 1. The server.
code=$(curl -s -o /dev/null -m 3 -w '%{http_code}' "http://127.0.0.1:$port/v1/health")
case "$code" in
    200|401) say ok "applemaild answers on port $port" ;;
    *) say WRONG "applemaild does not answer on port $port (./run starts the installed one)"; bad=1 ;;
esac

# 2. Mail itself.
pid=$(pgrep -x Mail | head -1)
if [ -z "$pid" ]; then
    say WRONG "Mail is not running: nothing can be sent or changed (applemaild --keep-mail-running starts it within 30 s)"
    exit 1
fi
say ok "Mail is running, pid $pid, since $(ps -o lstart= -p "$pid" | sed 's/  */ /g')"

# 3. Hidden since its start: then no window comes to the screen for a send.
if lsappinfo info com.apple.mail 2>/dev/null | head -2 | grep -q '(hidden)'; then
    say ok "Mail is hidden: a send shows no window"
else
    say note "Mail is not hidden: every send shows a window for about half a second, until Mail is quit and started by applemaild"
fi

# 4. The threads a scripted message can cost Mail for good, and Mail's database.
f=$(mktemp)
sample "$pid" 1 -file "$f" >/dev/null 2>&1
stuck=$(grep -c 'Thread_.*ComposeBackEnd' "$f")
waiting=$(grep -c 'EFFuture result:\]' "$f")
locked=$(grep -c '_lockForConnectionType' "$f")
all=$(grep -c '^ *[0-9]* Thread_' "$f")
rm -f "$f"
if [ "$all" -eq 0 ]; then
    say WRONG "could not sample Mail (the sample tool gave nothing)"; bad=1
else
    if [ "$stuck" -eq 0 ]; then
        say ok "no stuck compose threads ($all threads in all)"
    elif [ "$stuck" -lt 25 ]; then
        say note "$stuck stuck compose threads ($waiting waiting for the editor): each scripted message is costing one; Mail stops answering at 30 to 60"
    else
        say WRONG "$stuck stuck compose threads: Mail is close to answering no script, or there already; it has to be quit and opened again"; bad=1
    fi
    if [ "$locked" -ge 3 ]; then
        say WRONG "$locked threads of Mail wait for its database: Mail records nothing and answers no script; it has to be quit and opened again"; bad=1
    fi
fi

# 5. The system feature flag that stops the lost thread (set by the owner, never by applemaild).
flags=/Library/Preferences/FeatureFlags/Domain/Mail.plist
if [ ! -r "$flags" ]; then
    if [ -e /Library/Preferences/FeatureFlags ]; then
        say note "the flag file is not readable by this user: Mail cannot read it either (sudo chmod -R a+rX /Library/Preferences/FeatureFlags)"
    else
        say note "the feature flag Mail/Linwood is not turned off: each scripted message costs Mail a thread"
    fi
elif [ "$(plutil -extract Linwood.Enabled raw "$flags" 2>/dev/null)" = false ]; then
    booted=$(sysctl -n kern.boottime | sed 's/^{ sec = \([0-9]*\),.*/\1/')
    written=$(stat -f %m "$flags")
    if [ "$written" -gt "$booted" ]; then
        say note "the feature flag Mail/Linwood is off, but the Mac was not restarted since: it does not count yet"
    else
        say ok "the feature flag Mail/Linwood is off and the Mac was restarted since"
    fi
else
    say note "the feature flag Mail/Linwood is not turned off: each scripted message costs Mail a thread"
fi

exit $bad
