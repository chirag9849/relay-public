-- Relay window for the Mac. install.sh fills in the install folder (the text @@TARGET@@) and builds this with
-- osacompile on the user's own Mac, so the app is never downloaded and Gatekeeper has nothing to block.
-- It decides nothing: it asks Relay's own files (pause.py) and opens the chat page.
property relayDir : "@@TARGET@@"
property chatUrl : "http://127.0.0.1:8765"

on statusLine()
	set answering to false
	try
		set code to do shell script "/usr/bin/curl -s -m 2 -o /dev/null -w '%{http_code}' " & chatUrl & "/ || true"
		if code is not "000" and code is not "" then set answering to true
	end try
	set pausedText to ""
	try
		set p to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " -c " & quoted form of "import pause; print('paused' if pause.is_paused() else 'on')"
		if p is "paused" then set pausedText to "Relay is PAUSED."
	end try
	if pausedText is "" then set pausedText to "Relay is on."
	if answering then
		return pausedText & return & "The chat server is answering at " & chatUrl
	else
		return pausedText & return & "The chat server is not answering. It starts at sign-in; run Check Relay for the reason."
	end if
end statusLine

on isPaused()
	try
		set p to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " -c " & quoted form of "import pause; print('paused' if pause.is_paused() else 'on')"
		return p is "paused"
	end try
	return false
end isPaused

-- An invite copy (it has activation_policy.json) updates itself from the person who invited you; the public edition
-- has no such file and no Update item.
on canUpdate()
	try
		do shell script "test -f " & quoted form of (relayDir & "/activation_policy.json")
		return true
	end try
	return false
end canUpdate

repeat
	set pauseLabel to "Pause Relay"
	if isPaused() then set pauseLabel to "Start Relay"
	set items_ to {"Open chat", pauseLabel, "Check Relay", "Change API key"}
	if canUpdate() then set end of items_ to "Update Relay"
	set picked to choose from list items_ with title "Relay" with prompt (statusLine()) OK button name "Go" cancel button name "Close"
	if picked is false then exit repeat
	set choice to item 1 of picked
	if choice is "Open chat" then
		open location chatUrl
	else if choice is "Update Relay" then
		-- in Terminal, so every step shows; the update rebuilds this app, so this window closes first.
		-- 'open' hands the file to Terminal without Apple Events, so macOS asks for no "control Terminal" permission.
		try
			do shell script "/usr/bin/open -a Terminal " & quoted form of (relayDir & "/bin/Update Relay.command")
		on error msg
			display dialog "Relay could not open Terminal for the update (" & msg & "). Open Terminal and type:" & return & return & (quoted form of (relayDir & "/bin/relay")) & " update" with title "Update Relay" buttons {"OK"} default button "OK" with icon caution
		end try
		exit repeat
	else if choice is "Change API key" then
		-- typed in Terminal (bin/Change Key.command runs 'relay key'): tested first, saved in the Keychain, used at once
		try
			do shell script "/usr/bin/open -a Terminal " & quoted form of (relayDir & "/bin/Change Key.command")
		on error msg
			display dialog "Relay could not open Terminal (" & msg & "). Open Terminal and type:" & return & return & (quoted form of (relayDir & "/bin/relay")) & " key" with title "Change API key" buttons {"OK"} default button "OK" with icon caution
		end try
	else if choice is "Check Relay" then
		try
			set res to do shell script (quoted form of (relayDir & "/check.sh")) & " 2>&1"
			display dialog res with title "Relay check" buttons {"OK"} default button "OK"
		on error msg
			display dialog msg with title "Relay check: something failed" buttons {"OK"} default button "OK" with icon caution
		end try
	else
		try
			do shell script (quoted form of (relayDir & "/bin/relay-python")) & " -c " & quoted form of "import pause; pause.toggle()"
		on error msg
			display dialog "Relay could not save the change: " & msg buttons {"OK"} default button "OK" with icon caution
		end try
	end if
end repeat
