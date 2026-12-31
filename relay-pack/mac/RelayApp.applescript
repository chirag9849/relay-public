-- Relay window for the Mac. install.sh fills in the install folder (the text @@TARGET@@) and builds this with
-- osacompile on the user's own Mac, so the app is never downloaded and Gatekeeper has nothing to block.
-- It decides nothing: it asks Relay's own files (pause.py) and opens the chat page.
property relayDir : "@@TARGET@@"
property chatUrl : "http://127.0.0.1:8765"

on isAnswering()
	try
		set code to do shell script "/usr/bin/curl -s -m 2 -o /dev/null -w '%{http_code}' " & chatUrl & "/ || true"
		if code is not "000" and code is not "" then return true
	end try
	return false
end isAnswering

on statusLine()
	set answering to isAnswering()
	set pausedText to ""
	try
		set p to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " -c " & quoted form of "import pause; print('paused' if pause.is_paused() else 'on')"
		if p is "paused" then set pausedText to "Relay is PAUSED."
	end try
	if pausedText is "" then set pausedText to "Relay is on."
	if answering then
		return pausedText & return & "Relay is working. Its chat page is " & chatUrl & return & "Built by Chirag"
	else
		return pausedText & return & "Relay is not answering. It starts when you sign in. Choose Check Relay to see why." & return & "Built by Chirag"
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

-- "Close Relay" in the menu bar ended the server; opening Relay starts it again (the server's start lifts "closed").
try
	do shell script (quoted form of (relayDir & "/bin/relay-python")) & " -c " & quoted form of "import os, pause, subprocess, time; pause.closed() and (subprocess.run(['launchctl', 'kickstart', 'gui/%d/com.relay.server' % os.getuid()]), time.sleep(2))"
end try

-- An item that hands over to the browser or Terminal ends the app: waiting behind them, the list came back unseen and macOS
-- showed "AppleEvent timed out" two minutes later (Intel Mac, 29 Dec 2026).
repeat
	set pauseLabel to "Pause Relay"
	if isPaused() then set pauseLabel to "Start Relay"
	set items_ to {"Open chat", "Take the tour", pauseLabel, "Check Relay", "Free models on/off", "Free model key", "Browsers"}
	if canUpdate() then set end of items_ to "Update Relay"
	set picked to choose from list items_ with title "Relay" with prompt (statusLine()) OK button name "Go" cancel button name "Close"
	if picked is false then exit repeat
	set choice to item 1 of picked
	if choice is "Open chat" then
		-- 'open' does not wait for the browser's answer; "open location" does, and froze this window (29 Dec 2026)
		do shell script "/usr/bin/open " & quoted form of chatUrl
		exit repeat
	else if choice is "Take the tour" then
		do shell script "/usr/bin/open " & quoted form of (chatUrl & "/tour")
		exit repeat
	else if choice is "Update Relay" then
		-- in Terminal, so every step shows; the update rebuilds this app, so this window closes first.
		-- 'open' hands the file to Terminal without Apple Events, so macOS asks for no "control Terminal" permission.
		try
			do shell script "/usr/bin/open -a Terminal " & quoted form of (relayDir & "/bin/Update Relay.command")
		on error msg
			display dialog "Relay could not open Terminal for the update (" & msg & "). Open Terminal and type:" & return & return & (quoted form of (relayDir & "/bin/relay")) & " update" with title "Update Relay" buttons {"OK"} default button "OK" with icon caution
		end try
		exit repeat
	else if choice is "Free models on/off" then
		-- free models (13 Dec 2026): 'relay free status|on|off' (data/free_models.json, the copy's own choice; never shows a key)
		set relayCmd to quoted form of (relayDir & "/bin/relay")
		try
			set st_ to do shell script relayCmd & " free status 2>&1 || true"
		on error msg
			set st_ to "Relay could not read the free models state (" & msg & ")."
		end try
		set answer_ to button returned of (display dialog st_ & return & return & "If you turn this on, Groq (a free AI service) answers simple messages and small side jobs. Private or sensitive text never leaves this computer. Groq does not use your text to train its AI." with title "Free models" buttons {"Close", "Turn off", "Turn on"} default button "Close")
		if answer_ is not "Close" then
			set act_ to "on"
			if answer_ is "Turn off" then set act_ to "off"
			try
				set res to do shell script relayCmd & " free " & act_ & " 2>&1 || true"
			on error msg
				set res to "Relay could not change it (" & msg & ")."
			end try
			display dialog res with title "Free models" buttons {"OK"} default button "OK"
		end if
	else if choice is "Free model key" then
		-- free models, one provider (28 Dec 2026): Terminal runs 'relay key --provider groq', which opens the sign-up page,
		-- shows the steps, takes the copied key, tests it and saves it in the Keychain (free_keys.py). Optional.
		if button returned of (display dialog "It is free and needs no bank card. If you set it up, Groq (a free AI service) does simple jobs instead of Claude, so you use less of your Claude limit. Terminal opens and shows you each step." & return & "Groq does not use your text to train its AI." with title "Free model key" buttons {"Skip", "Set it up"} default button "Set it up") is "Set it up" then
			try
				do shell script "/usr/bin/open -a Terminal " & quoted form of (relayDir & "/bin/Free Key groq.command")
			on error msg
				display dialog "Relay could not open Terminal (" & msg & "). Open Terminal and type:" & return & return & (quoted form of (relayDir & "/bin/relay")) & " key --provider groq" with title "Free model key" buttons {"OK"} default button "OK" with icon caution
			end try
			exit repeat
		end if
	else if choice is "Browsers" then
		-- every Chromium browser and profile on this Mac (browsers.py): pick one, Relay copies the extension folder's path and
		-- opens that browser's extensions page on that profile (a browser cannot take an unpacked extension silently)
		try
			set listing_ to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " " & quoted form of (relayDir & "/browsers.py") & " list --menu --relay " & quoted form of relayDir
			if listing_ is "" then
				display dialog "No Chromium browser (Brave, Chrome, Edge, Vivaldi, Opera, Arc) was found in Applications." buttons {"OK"} default button "OK" with title "Browsers"
			else
				set labels_ to {}
				set ids_ to {}
				set oldDelims to AppleScript's text item delimiters
				repeat with ln_ in paragraphs of listing_
					set AppleScript's text item delimiters to tab
					set parts_ to text items of (contents of ln_)
					set AppleScript's text item delimiters to oldDelims
					if (count of parts_) is 4 then
						set end of labels_ to (item 3 of parts_) & "  (" & (item 4 of parts_) & ")"
						set end of ids_ to {item 1 of parts_, item 2 of parts_}
					end if
				end repeat
				set picked_ to choose from list labels_ with title "Browsers" with prompt "Pick the browser profile that should get Relay's small box (the chip), then press Add. Seen means Relay already works there. Profile names stay on this Mac." OK button name "Add" cancel button name "Cancel"
				if picked_ is not false then
					repeat with i from 1 to count of labels_
						if (item i of labels_) is (item 1 of picked_) then
							set pair_ to item i of ids_
							set steps_ to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " " & quoted form of (relayDir & "/browsers.py") & " add " & quoted form of (item 1 of pair_) & " " & quoted form of (item 2 of pair_) & " --text --relay " & quoted form of relayDir & " 2>&1 || true"
							display dialog steps_ with title "Add Relay to the browser" buttons {"OK"} default button "OK"
							exit repeat
						end if
					end repeat
				end if
			end if
		on error msg
			display dialog "Relay could not list the browsers: " & msg buttons {"OK"} default button "OK" with icon caution
		end try
	else if choice is "Check Relay" then
		try
			set res to do shell script (quoted form of (relayDir & "/check.sh")) & " 2>&1; true" -- a failed row must still show the list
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
		-- "Close Relay" ended the server: un-pausing alone would leave it gone, so Start Relay starts it too
		if choice is "Start Relay" and not isAnswering() then
			try
				do shell script "/bin/launchctl kickstart gui/$(/usr/bin/id -u)/com.relay.server"
				delay 2
			on error msg
				display dialog "Relay could not start (" & msg & "). Restart your Mac and it starts by itself." buttons {"OK"} default button "OK" with icon caution
			end try
		end if
	end if
end repeat
