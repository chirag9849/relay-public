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
	set items_ to {"Open chat", pauseLabel, "Check Relay", "Change API key", "Free models on/off", "Free model key", "Browsers"}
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
	else if choice is "Free models on/off" then
		-- free models (13 Dec 2026): 'relay free status|on|off' (data/free_models.json, the copy's own choice; never shows a key)
		set relayCmd to quoted form of (relayDir & "/bin/relay")
		try
			set st to do shell script relayCmd & " free status 2>&1 || true"
		on error msg
			set st to "Relay could not read the free models state (" & msg & ")."
		end try
		set answer_ to button returned of (display dialog st & return & return & "Simple messages and small side tasks can be answered free by Groq or Gemini. Private or sensitive text never leaves this computer. Google's free Gemini tier may use the text sent to it to improve its products; Groq does not train on it." with title "Free models" buttons {"Close", "Turn off", "Turn on"} default button "Close")
		if answer_ is not "Close" then
			set act to "on"
			if answer_ is "Turn off" then set act to "off"
			try
				set res to do shell script relayCmd & " free " & act & " 2>&1 || true"
			on error msg
				set res to "Relay could not change it (" & msg & ")."
			end try
			display dialog res with title "Free models" buttons {"OK"} default button "OK"
		end if
	else if choice is "Free model key" then
		-- free models (Groq, Gemini, OpenRouter): the key is typed in Terminal (bin/Free Key <name>.command
		-- runs 'relay key --provider <name>'): tested with one tiny free call, saved in the Keychain, used at once
		set provs to choose from list {"Groq (free, no card)", "Google Gemini (free tier; Google may use the text sent to it to improve its products)", "OpenRouter (free models only)"} with title "Free model key" with prompt "Which free AI model service is the key for? Simple messages and small side tasks can then be answered free. Switch it on after: Free models on/off." OK button name "Next" cancel button name "Cancel"
		if provs is not false then
			set pname to "groq"
			if (item 1 of provs) starts with "Google" then set pname to "gemini"
			if (item 1 of provs) starts with "OpenRouter" then set pname to "openrouter"
			try
				do shell script "/usr/bin/open -a Terminal " & quoted form of (relayDir & "/bin/Free Key " & pname & ".command")
			on error msg
				display dialog "Relay could not open Terminal (" & msg & "). Open Terminal and type:" & return & return & (quoted form of (relayDir & "/bin/relay")) & " key --provider " & pname with title "Free model key" buttons {"OK"} default button "OK" with icon caution
			end try
		end if
	else if choice is "Browsers" then
		-- every Chromium browser and profile on this Mac (browsers.py): pick one, Relay copies the extension folder's path and
		-- opens that browser's extensions page on that profile (a browser cannot take an unpacked extension silently)
		try
			set listing to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " " & quoted form of (relayDir & "/browsers.py") & " list --menu --relay " & quoted form of relayDir
			if listing is "" then
				display dialog "No Chromium browser (Brave, Chrome, Edge, Vivaldi, Opera, Arc) was found in Applications." buttons {"OK"} default button "OK" with title "Browsers"
			else
				set labels to {}
				set ids to {}
				set oldDelims to AppleScript's text item delimiters
				repeat with ln in paragraphs of listing
					set AppleScript's text item delimiters to tab
					set parts to text items of (contents of ln)
					set AppleScript's text item delimiters to oldDelims
					if (count of parts) is 4 then
						set end of labels to (item 3 of parts) & "  (" & (item 4 of parts) & ")"
						set end of ids to {item 1 of parts, item 2 of parts}
					end if
				end repeat
				set picked_ to choose from list labels with title "Browsers" with prompt "Add Relay's chip to which browser profile? Seen means Relay already heard from it. Profile names stay on this Mac." OK button name "Add" cancel button name "Cancel"
				if picked_ is not false then
					repeat with i from 1 to count of labels
						if (item i of labels) is (item 1 of picked_) then
							set pair to item i of ids
							set steps to do shell script (quoted form of (relayDir & "/bin/relay-python")) & " " & quoted form of (relayDir & "/browsers.py") & " add " & quoted form of (item 1 of pair) & " " & quoted form of (item 2 of pair) & " --text --relay " & quoted form of relayDir & " 2>&1 || true"
							display dialog steps with title "Add Relay to the browser" buttons {"OK"} default button "OK"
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
