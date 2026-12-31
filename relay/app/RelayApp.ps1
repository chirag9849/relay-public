<#
  The Relay window: is Relay working, is there an update, is the setup complete. Opened by the Relay icon on the Desktop
  (started by powershell.exe -File app\RelayApp.ps1, no VBScript). It decides nothing itself: the update is updater.py, the pause is pause.py, the list is
  Check-Relay.ps1. Every check runs in a hidden process, so the window never freezes. Without activation_policy.json
  there is no version card. The Claude plan row's Fix button opens Check-Relay.ps1 -Only plan.
  The Free models card shows On or Off and what went today (`relay free status`, run hidden; the owner's copy
  `relay offload status`), switches it with `relay free on|off` (owner: `relay offload on|off`), and "Set it up" (the guided sign-up) tests the Groq key with one tiny free call and keeps it (Check-Relay.ps1 -Only freekey).
  The Browsers card (13 Dec 2026, only where browsers.py is): each Chromium browser found on this PC and each of its profiles, with
  Seen or Not yet and an Add button. Add copies the extension folder's path, starts that browser on that profile with its
  extensions page open (browsers.py add), and the card shows it once Relay hears from the new install (Invoke-Refresh).
  Profile names are shown here only, never sent anywhere.
  The Picks card (31 Dec 2026): how the running server picks now (the "plan" of /api/status, the Relay page's lines)
  and, only where an API key is saved, one switch between the person's Claude plan and it (POST /api/plan). Hidden until
  the server says. While the plan is on, Check again makes no paid key test and a missing key is not a fault.
  The Memory button (only where chatsearch_bridge.py is) runs `chatsearch page open` hidden and shows one plain line.
  Parts (10 Dec 2026, only where the installer put Relay-Parts.ps1): each part a friend can choose, Installed or Not
  installed, with Add or Remove. The button runs Relay-Parts.ps1 hidden (Remove asks first), then the list is read again.
  -Shot <png> is for tests: no window; it waits for the checks, presses -Press (button names), writes the picture and
  <png>.json, and ends. The .json also has "contrast": every text's colour against what is behind it, as drawn, hovered,
  switched off and selected, lowest first. A button written "Update&" is pictured while it still runs.
#>
param(
    [string]$Root = '',
    [string]$Shot = '',
    [string]$Press = ''
)

$ErrorActionPreference = 'Stop'
if (-not $Root) { $Root = Split-Path $PSScriptRoot -Parent }
$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\')
$Data = Join-Path $Root 'data'
$HasUpdates = Test-Path -LiteralPath (Join-Path $Root 'activation_policy.json')
$Checker = Join-Path $Root 'Check-Relay.ps1'
$PartsTool = Join-Path $Root 'Relay-Parts.ps1'     # only an installed copy has it (never the owner's own folder)
if (-not (Test-Path -LiteralPath $Checker)) { $Checker = Join-Path (Split-Path $Root -Parent) 'relay-pack\src\Check-Relay.ps1' }

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
Add-Type -Namespace RelayApp -Name Win -MemberDefinition @'
[DllImport("shell32.dll", CharSet = CharSet.Unicode)] public static extern int SetCurrentProcessExplicitAppUserModelID(string id);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
[DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr h, int attr, ref int v, int size);
'@

# one window: a second click on the icon brings the first to the front
if (-not $Shot) {
    $first = $false
    $script:mutex = New-Object System.Threading.Mutex($true, 'Local\RelayAppWindow', [ref]$first)
    if (-not $first) {
        $h = [RelayApp.Win]::FindWindow([NullString]::Value, 'Relay')
        if ($h -ne [IntPtr]::Zero) { [void][RelayApp.Win]::ShowWindow($h, 9); [void][RelayApp.Win]::SetForegroundWindow($h) }
        exit 0
    }
    [void][RelayApp.Win]::SetCurrentProcessExplicitAppUserModelID('Relay.App')
}

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Relay" Width="440" Height="690" MinWidth="380" MinHeight="420" WindowStartupLocation="CenterScreen"
        Background="#06080e" FontFamily="Segoe UI" FontSize="14" Foreground="#f4f6fc" UseLayoutRounding="True">
  <Window.Resources>
    <!-- Dark window: WPF's own controls bring black text and light parts, so every kind gets its colours here.
         Text must stay at 4.5:1 or more in every state (tests/test_relay_app.py measures it). -->
    <Style TargetType="TextBlock"><Setter Property="Foreground" Value="#f4f6fc"/></Style>
    <Style TargetType="RadioButton"><Setter Property="Foreground" Value="#f4f6fc"/></Style>
    <Style TargetType="CheckBox"><Setter Property="Foreground" Value="#f4f6fc"/></Style>
    <Style TargetType="TextBox">
      <Setter Property="Background" Value="#06080e"/><Setter Property="Foreground" Value="#c8d0e4"/><Setter Property="BorderBrush" Value="#283450"/>
      <Setter Property="CaretBrush" Value="#f4f6fc"/><Setter Property="SelectionBrush" Value="#1e6cff"/>
    </Style>
    <Style TargetType="PasswordBox">
      <Setter Property="Background" Value="#06080e"/><Setter Property="Foreground" Value="#f4f6fc"/><Setter Property="BorderBrush" Value="#283450"/>
      <Setter Property="CaretBrush" Value="#f4f6fc"/><Setter Property="SelectionBrush" Value="#1e6cff"/>
    </Style>
    <Style TargetType="ToolTip">
      <Setter Property="Background" Value="#101726"/><Setter Property="Foreground" Value="#f4f6fc"/><Setter Property="BorderBrush" Value="#3a4868"/>
    </Style>
    <Style x:Key="Thumb" TargetType="Thumb">
      <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="Thumb">
        <Border Background="#6b7690" CornerRadius="4" Margin="2,0"/>
      </ControlTemplate></Setter.Value></Setter>
    </Style>
    <Style TargetType="ScrollBar">
      <Style.Triggers><Trigger Property="Orientation" Value="Vertical">
        <Setter Property="Width" Value="12"/><Setter Property="MinWidth" Value="12"/><Setter Property="Background" Value="#06080e"/>
        <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="ScrollBar">
          <Border Background="{TemplateBinding Background}">
            <Track x:Name="PART_Track" IsDirectionReversed="True">
              <Track.DecreaseRepeatButton><RepeatButton Command="ScrollBar.PageUpCommand" Opacity="0" Focusable="False"/></Track.DecreaseRepeatButton>
              <Track.Thumb><Thumb Style="{StaticResource Thumb}"/></Track.Thumb>
              <Track.IncreaseRepeatButton><RepeatButton Command="ScrollBar.PageDownCommand" Opacity="0" Focusable="False"/></Track.IncreaseRepeatButton>
            </Track>
          </Border>
        </ControlTemplate></Setter.Value></Setter>
      </Trigger></Style.Triggers>
    </Style>
    <Style TargetType="Button">
      <Setter Property="Background" Value="#101726"/><Setter Property="Foreground" Value="#f4f6fc"/>
      <Setter Property="BorderBrush" Value="#3a4868"/><Setter Property="Padding" Value="14,6"/>
      <Setter Property="Cursor" Value="Hand"/><Setter Property="VerticalAlignment" Value="Center"/>
      <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="Button">
        <Border x:Name="b" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="1"
                CornerRadius="8" Padding="{TemplateBinding Padding}"><ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/></Border>
        <ControlTemplate.Triggers>
          <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="b" Property="BorderBrush" Value="#c8d0e4"/></Trigger>
          <Trigger Property="IsKeyboardFocused" Value="True"><Setter TargetName="b" Property="BorderBrush" Value="#f4f6fc"/></Trigger>
          <Trigger Property="IsEnabled" Value="False">
            <Setter TargetName="b" Property="Background" Value="#101726"/><Setter TargetName="b" Property="BorderBrush" Value="#283450"/>
            <Setter Property="Foreground" Value="#96a0b6"/>
          </Trigger>
        </ControlTemplate.Triggers>
      </ControlTemplate></Setter.Value></Setter>
    </Style>
    <Style x:Key="Blue" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
      <Setter Property="Background" Value="#1e6cff"/><Setter Property="BorderBrush" Value="#1e6cff"/><Setter Property="Foreground" Value="#ffffff"/>
    </Style>
    <Style x:Key="Card" TargetType="Border">
      <Setter Property="Background" Value="#101726"/><Setter Property="BorderBrush" Value="#283450"/><Setter Property="BorderThickness" Value="1"/>
      <Setter Property="CornerRadius" Value="12"/><Setter Property="Padding" Value="16,14"/><Setter Property="Margin" Value="0,0,0,12"/>
    </Style>
  </Window.Resources>
  <ScrollViewer VerticalScrollBarVisibility="Auto" Background="#06080e">
    <StackPanel x:Name="Body" Margin="20">
      <DockPanel Margin="2,0,0,14">
        <Image x:Name="Logo" Width="36" Height="36" Margin="0,0,12,0"/>
        <TextBlock DockPanel.Dock="Right" Text="Built by Chirag" FontSize="9" Foreground="#96a0b6" VerticalAlignment="Bottom"/>
        <TextBlock Text="Relay" FontSize="26" FontWeight="Bold" VerticalAlignment="Center"/>
      </DockPanel>
      <Border x:Name="StartCard" Style="{StaticResource Card}" BorderBrush="#ff7050" Visibility="Collapsed">
        <StackPanel>
          <TextBlock x:Name="StartLine" FontSize="15" FontWeight="SemiBold" TextWrapping="Wrap"/>
          <WrapPanel Margin="0,10,0,0">
            <Button x:Name="StartFix" Style="{StaticResource Blue}" Margin="0,0,10,0"/>
            <Button x:Name="StartLater" Content="Not now"/>
          </WrapPanel>
        </StackPanel>
      </Border>
      <Border Style="{StaticResource Card}">
        <DockPanel>
          <Button x:Name="Power" DockPanel.Dock="Right" Content="Pause" Margin="12,0,0,0" Visibility="Collapsed"/>
          <Ellipse x:Name="Dot" Width="12" Height="12" Fill="#96a0b6" Margin="0,0,12,0" VerticalAlignment="Center"/>
          <StackPanel VerticalAlignment="Center">
            <TextBlock x:Name="Status" Text="Checking Relay..." FontSize="17" FontWeight="SemiBold" TextWrapping="Wrap"/>
            <TextBlock x:Name="StatusNote" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Visibility="Collapsed"/>
          </StackPanel>
        </DockPanel>
      </Border>
      <Border x:Name="AdminCard" Style="{StaticResource Card}" Visibility="Collapsed">
        <StackPanel>
          <TextBlock Text="Admin mode" FontSize="15" FontWeight="SemiBold"/>
          <StackPanel x:Name="AdminAsk">
            <TextBlock x:Name="AdminPassLabel" FontSize="13" Margin="0,8,0,0"/>
            <PasswordBox x:Name="AdminPass" Margin="0,4,0,0" Padding="6"/>
            <StackPanel x:Name="AdminAgain">
              <TextBlock Text="Type it again" FontSize="13" Margin="0,8,0,0"/>
              <PasswordBox x:Name="AdminPass2" Margin="0,4,0,0" Padding="6"/>
            </StackPanel>
            <Button x:Name="AdminGo" Content="Unlock" Style="{StaticResource Blue}" HorizontalAlignment="Left" Margin="0,10,0,0"/>
          </StackPanel>
          <ProgressBar x:Name="AdminBar" Height="6" Margin="0,10,0,0" Background="#283450" Foreground="#1e6cff" BorderThickness="0" Visibility="Collapsed"/>
          <TextBlock x:Name="AdminNote" FontSize="13" TextWrapping="Wrap" Margin="0,8,0,0" Visibility="Collapsed"/>
          <StackPanel x:Name="AdminOn" Margin="0,8,0,0">
            <StackPanel x:Name="AdminParts"/>
            <Button x:Name="AdminLink" Content="Open your savings page" HorizontalAlignment="Left" Margin="0,8,0,0"/>
            <Button x:Name="AdminOff" Content="Turn off admin mode" FontSize="12" Padding="8,3" HorizontalAlignment="Left" Margin="0,10,0,0"/>
          </StackPanel>
        </StackPanel>
      </Border>
      <Border x:Name="PlanCard" Style="{StaticResource Card}" Visibility="Collapsed">
        <StackPanel>
          <DockPanel>
            <Button x:Name="PlanSwitch" DockPanel.Dock="Right" Content="Use API key" Margin="12,0,0,0"/>
            <Ellipse x:Name="PlanDot" Width="12" Height="12" Margin="0,0,12,0" VerticalAlignment="Center"/>
            <TextBlock x:Name="PlanLine" FontSize="15" FontWeight="SemiBold" TextWrapping="Wrap" VerticalAlignment="Center"/>
          </DockPanel>
          <DockPanel x:Name="PlanAccount" Margin="0,10,0,0" Visibility="Collapsed">
            <Button x:Name="PlanSign" DockPanel.Dock="Right" Margin="12,0,0,0"/>
            <TextBlock x:Name="PlanWho" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" VerticalAlignment="Center"/>
          </DockPanel>
        </StackPanel>
      </Border>
      <Border x:Name="TourCard" Style="{StaticResource Card}" Visibility="Collapsed">
        <DockPanel>
          <Button x:Name="Tour" DockPanel.Dock="Right" Content="Take the tour" Style="{StaticResource Blue}" Margin="12,0,0,0"/>
          <StackPanel VerticalAlignment="Center">
            <TextBlock Text="How to use Relay" FontSize="15" FontWeight="SemiBold" TextWrapping="Wrap"/>
            <TextBlock Text="It takes about half a minute." Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap"/>
          </StackPanel>
        </DockPanel>
      </Border>
      <Border x:Name="VersionCard" Style="{StaticResource Card}">
        <StackPanel>
          <DockPanel>
            <Button x:Name="Update" DockPanel.Dock="Right" Content="Update" Style="{StaticResource Blue}" Margin="12,0,0,0" Visibility="Collapsed"/>
            <StackPanel VerticalAlignment="Center">
              <TextBlock x:Name="Version" Text="Looking for updates..." FontSize="15" FontWeight="SemiBold" TextWrapping="Wrap"/>
              <TextBlock x:Name="VersionNote" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Visibility="Collapsed"/>
            </StackPanel>
          </DockPanel>
          <TextBox x:Name="Lines" Visibility="Collapsed" Margin="0,12,0,0" MaxHeight="190" IsReadOnly="True" TextWrapping="Wrap"
                   Padding="8" FontFamily="Consolas" FontSize="12" VerticalScrollBarVisibility="Auto"/>
        </StackPanel>
      </Border>
      <Border x:Name="FreeCard" Style="{StaticResource Card}">
        <StackPanel>
          <DockPanel>
            <Button x:Name="FreeToggle" DockPanel.Dock="Right" Content="Switch on" Margin="12,0,0,0" IsEnabled="False"/>
            <StackPanel VerticalAlignment="Center">
              <TextBlock Text="Free models" FontSize="15" FontWeight="SemiBold"/>
              <TextBlock x:Name="FreeState" Text="Checking..." FontSize="13" TextWrapping="Wrap"/>
              <TextBlock x:Name="FreeNote" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Visibility="Collapsed"/>
            </StackPanel>
          </DockPanel>
          <TextBlock x:Name="FreeMoved" Foreground="#ff7050" FontSize="13" TextWrapping="Wrap" Margin="0,8,0,0" Visibility="Collapsed"/>
          <Button x:Name="FreeKeyOpen" Content="Set it up" HorizontalAlignment="Left" Margin="0,10,0,0"/>
          <StackPanel x:Name="FreeKeyBox" Visibility="Collapsed" Margin="0,10,0,0">
            <TextBlock Text="Free, with no card. Simple tasks go to Groq instead of Claude, which saves your Claude usage." FontSize="13" TextWrapping="Wrap"/>
            <TextBlock Text="Groq does not train on what it gets." FontSize="13" TextWrapping="Wrap"/>
            <WrapPanel Margin="0,10,0,4">
              <Button x:Name="FreeSignUp" Content="Open the sign-up page" Style="{StaticResource Blue}" Margin="0,0,8,0"/>
              <Button x:Name="FreeSkip" Content="Skip"/>
            </WrapPanel>
            <TextBlock Text="1. Sign in, or make a free account with Google or your email address. The page says that continuing accepts Groq's Services Agreement, so read it there and decide for yourself." FontSize="13" TextWrapping="Wrap" Margin="0,6,0,0"/>
            <TextBlock Text="2. Press Create API Key and give it any name, for example Relay." FontSize="13" TextWrapping="Wrap" Margin="0,4,0,0"/>
            <TextBlock Text="3. Press Copy. Groq shows the key only once." FontSize="13" TextWrapping="Wrap" Margin="0,4,0,0"/>
            <TextBlock x:Name="FreeKeyNote" FontSize="13" FontWeight="SemiBold" TextWrapping="Wrap" Margin="0,10,0,0" Visibility="Collapsed"/>
            <TextBlock Text="Or paste the key here" FontSize="13" Margin="0,10,0,0"/>
            <PasswordBox x:Name="FreeKey" Margin="0,4,0,0" Padding="6"/>
            <Button x:Name="FreeKeySave" Content="Test and save" HorizontalAlignment="Left" Margin="0,8,0,0"/>
          </StackPanel>
        </StackPanel>
      </Border>
      <Border x:Name="BrowsersCard" Style="{StaticResource Card}" Visibility="Collapsed">
        <StackPanel>
          <TextBlock Text="Browsers" FontSize="15" FontWeight="SemiBold"/>
          <TextBlock x:Name="BrowsersNote" Text="Add Relay to each browser and profile where you use Claude." Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Margin="0,2,0,4"/>
          <StackPanel x:Name="BrowserRows"/>
          <TextBox x:Name="BrowserSteps" Visibility="Collapsed" Margin="0,8,0,0" IsReadOnly="True" TextWrapping="Wrap"
                   Padding="8" FontSize="12.5"/>
        </StackPanel>
      </Border>
      <DockPanel Margin="2,6,0,8">
        <Button x:Name="Again" DockPanel.Dock="Right" Content="Check again" IsEnabled="False"/>
        <Button x:Name="Memory" DockPanel.Dock="Right" Content="Relay Memory" Margin="0,0,8,0" Visibility="Collapsed"/>
        <TextBlock Text="Setup" FontSize="17" FontWeight="SemiBold" VerticalAlignment="Center"/>
      </DockPanel>
      <TextBlock x:Name="MemoryNote" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Margin="2,0,0,8" Visibility="Collapsed"/>
      <TextBlock x:Name="SetupNote" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Margin="2,0,0,8"/>
      <StackPanel x:Name="Rows"/>
      <StackPanel x:Name="PartsBox" Visibility="Collapsed" Margin="0,16,0,0">
        <TextBlock Text="Parts" FontSize="17" FontWeight="SemiBold" Margin="2,0,0,4"/>
        <TextBlock x:Name="PartsNote" Foreground="#96a0b6" FontSize="13" TextWrapping="Wrap" Margin="2,0,0,8"
                   Text="Add or remove any part. Relay itself always stays."/>
        <StackPanel x:Name="PartRows"/>
      </StackPanel>
    </StackPanel>
  </ScrollViewer>
</Window>
'@
$win = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xaml))
$ui = @{}
foreach ($n in 'Body', 'Logo', 'Dot', 'Status', 'StatusNote', 'Power', 'TourCard', 'Tour', 'PlanCard', 'PlanDot', 'StartCard', 'StartLine', 'StartFix', 'StartLater', 'PlanLine', 'PlanSwitch', 'PlanAccount', 'PlanSign', 'PlanWho', 'VersionCard', 'Version', 'VersionNote', 'Update', 'Lines', 'Again', 'Memory', 'MemoryNote', 'SetupNote', 'Rows', 'PartsBox', 'PartsNote', 'PartRows',
    'AdminCard', 'AdminAsk', 'AdminPassLabel', 'AdminPass', 'AdminAgain', 'AdminPass2', 'AdminGo', 'AdminBar', 'AdminNote', 'AdminOn', 'AdminParts', 'AdminLink', 'AdminOff',
    'BrowsersCard', 'BrowsersNote', 'BrowserRows', 'BrowserSteps', 'FreeCard', 'FreeToggle', 'FreeState', 'FreeNote', 'FreeKeyOpen', 'FreeKeyBox', 'FreeMoved', 'FreeSignUp', 'FreeSkip', 'FreeKey', 'FreeKeySave', 'FreeKeyNote') { $ui[$n] = $win.FindName($n) }
$ico = Join-Path $PSScriptRoot 'relay.ico'
if (Test-Path -LiteralPath $ico) {
    try { $win.Icon = [Windows.Media.Imaging.BitmapFrame]::Create([Uri]$ico, 'None', 'OnLoad') } catch { }   # OnLoad: an update can replace the file
    try { $ui.Logo.Source = $win.Icon.Decoder.Frames | Sort-Object PixelWidth | Select-Object -Last 1 } catch { }
}
$win.Add_SourceInitialized({
    $dark = 1
    try { [void][RelayApp.Win]::DwmSetWindowAttribute((New-Object Windows.Interop.WindowInteropHelper $win).Handle, 20, [ref]$dark, 4) } catch { }
})
if (-not $HasUpdates) { $ui.VersionCard.Visibility = 'Collapsed' }
# Memory (Relay Memory, the owner's Chat Search) shows only where chatsearch_bridge.py is: a friend pack does not carry it
$Bridge = Join-Path $Root 'chatsearch_bridge.py'
if (Test-Path -LiteralPath $Bridge) { $ui.Memory.Visibility = 'Visible' }

$brush = New-Object Windows.Media.BrushConverter
function Get-Brush([string]$hex) { return $brush.ConvertFromString($hex) }
$Green = '#3ad07a'; $Warn = '#ff7050'; $Dim = '#96a0b6'

# ---- hidden processes: each writes to a file, the timer reads it
$Temp = Join-Path ([IO.Path]::GetTempPath()) ('relay-app-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $Temp)
$script:jobs = @{}
function Get-Python {
    $f = Join-Path $Root 'pythonw.path'
    if (Test-Path -LiteralPath $f) { return (([string](Get-Content -LiteralPath $f -TotalCount 1)).Trim() -replace 'pythonw\.exe$', 'python.exe') }
    return (Get-Command python -CommandType Application | Select-Object -First 1).Source
}
function Get-Pythonw {
    # The windowless Python the server runs under (pythonw.path from the installer, else the usual place, else PATH).
    $f = Join-Path $Root 'pythonw.path'
    if (Test-Path -LiteralPath $f) {
        $p = ([string](Get-Content -LiteralPath $f -TotalCount 1)).Trim()
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    $own = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\Python\Python314\pythonw.exe'
    if (Test-Path -LiteralPath $own) { return $own }
    $c = Get-Command 'pythonw.exe' -ErrorAction SilentlyContinue
    if ($c -and $c.Source) { return $c.Source }
    return 'pythonw.exe'
}
function ConvertTo-Args([string[]]$List) { return (($List | ForEach-Object { if ($_ -match '[\s]') { '"' + $_ + '"' } else { $_ } }) -join ' ') }
function Start-Job2([string]$Name, [string]$Exe, [string[]]$List, [scriptblock]$Done) {
    $out = Join-Path $Temp "$Name.out"; $in = Join-Path $Temp "$Name.in"
    if (-not (Test-Path -LiteralPath $in)) { [IO.File]::WriteAllText($in, '') }   # always empty; the last run may still hold it
    $p = Start-Process -FilePath $Exe -ArgumentList (ConvertTo-Args $List) -WindowStyle Hidden -PassThru -WorkingDirectory $env:WINDIR -RedirectStandardInput $in -RedirectStandardOutput $out -RedirectStandardError (Join-Path $Temp "$Name.err")
    [void]$p.Handle   # without this the exit code is empty
    $script:jobs[$Name] = @{ P = $p; Out = $out; Done = $Done }
}
function Start-PowerShellFile([string]$Name, [string[]]$List, [scriptblock]$Done) {
    Start-Job2 $Name 'powershell.exe' (@('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File') + $List) $Done
}
function Read-Shared([string]$Path) {
    try {
        $fs = New-Object IO.FileStream($Path, 'Open', 'Read', 'ReadWrite, Delete')
        try { return (New-Object IO.StreamReader($fs, [Text.Encoding]::Default)).ReadToEnd() } finally { $fs.Dispose() }
    } catch { return '' }
}

# ---- what is known so far
$script:checks = $null      # the list from Check-Relay.ps1
$script:parts = $null       # the parts from Check-Relay.ps1 (id, name, plain, on); none from an older checker
$script:state = ''          # activation: ok, off, not_activated, cancelled, lapsed
$script:newer = ''
$script:updating = $false

function Test-Paused {
    try {
        $j = Get-Content -Raw -LiteralPath (Join-Path $Data 'pause.json') | ConvertFrom-Json
        if ($j.paused -ne $true) { return $false }
        return ($null -eq $j.until) -or ([double]$j.until -gt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    } catch { return $false }
}
function Test-Closed {      # "Close Relay" on the icon beside the clock (tray.py)
    try { return (Get-Content -Raw -LiteralPath (Join-Path $Data 'pause.json') | ConvertFrom-Json).closed -eq $true } catch { return $false }
}
function Get-Row([string]$Id) { return @($script:checks | Where-Object { $_.id -eq $Id })[0] }
function Show-Text($Block, [string]$Text) { $Block.Text = $Text; $Block.Visibility = $(if ($Text) { 'Visible' } else { 'Collapsed' }) }
function Set-Power([string]$Text) { $ui.Power.Content = $Text; $ui.Power.Visibility = $(if ($Text) { 'Visible' } else { 'Collapsed' }) }

function Show-Status {
    $script:action = ''
    $server = Get-Row 'server'
    $todo = @($script:checks | Where-Object { $_ -and $_.status -eq 'NOT YET' -and $_.id -in 'python', 'files', 'plan', 'hooks' })
    $set = {
        param($Text, $Note, $Color, $Button, $Action)
        $ui.Status.Text = $Text; Show-Text $ui.StatusNote $Note; $ui.Dot.Fill = Get-Brush $Color; Set-Power $Button; $script:action = $Action
    }
    if ($script:updating) { & $set 'Relay is updating' 'Leave this window open.' $Dim '' '' }
    elseif (Test-Closed) { & $set 'Relay is closed' 'It will not choose a model until you press Start.' $Dim 'Start' 'start' }
    elseif (Test-Paused) { & $set 'Relay is paused' 'It does nothing until you start it.' $Dim 'Start' 'toggle' }
    elseif ($script:state -eq 'not_activated') { & $set 'Not activated on this PC' 'Press Activate, then type the PIN you were given (like ABCD-2345).' $Warn 'Activate' 'activate' }
    elseif ($script:state -eq 'cancelled') { & $set 'Your access was switched off' 'Ask the person who invited you for a new PIN.' $Warn 'Activate' 'activate' }
    elseif ($script:state -eq 'lapsed') { & $set 'Relay is off' 'It could not confirm your access for 3 days. Connect to the internet and press Check again.' $Warn '' '' }
    elseif (-not $script:checks) { & $set 'Checking Relay...' '' $Dim '' '' }
    elseif ($server.status -ne 'OK') { & $set 'Relay is not running' '' $Warn 'Start' 'start' }
    elseif ($todo.Count) { & $set 'Relay needs attention' 'See the list below.' $Warn 'Pause' 'toggle' }
    else { & $set 'Relay is working' $(if ($HasUpdates -and $script:state -eq 'ok') { 'Activated on this PC' } else { '' }) $Green 'Pause' 'toggle' }
    $ui.TourCard.Visibility = $(if ($script:action -eq 'toggle' -and $server.status -eq 'OK') { 'Visible' } else { 'Collapsed' })   # the server serves the tour
    if ($ui.Power.Content -eq 'Pause') { $ui.Power.ToolTip = 'Relay does nothing until you press Start' } else { $ui.Power.ToolTip = $null }
}

function Add-Row($Id, [string]$Label, [string]$Word, [string]$Color, [string]$Note, [string]$Button) {
    $b = New-Object Windows.Controls.Border
    $b.BorderBrush = Get-Brush '#1c2640'; $b.BorderThickness = '0,1,0,0'; $b.Padding = '2,9'
    $d = New-Object Windows.Controls.DockPanel
    if ($Button) {
        $btn = New-Object Windows.Controls.Button
        $btn.Content = $Button; $btn.Tag = $Id; $btn.Padding = '12,3'; $btn.Margin = '10,0,0,0'
        [Windows.Automation.AutomationProperties]::SetName($btn, "$Button $Label")
        $btn.Add_Click({ param($s) Invoke-Fix ([string]$s.Tag) })
        [Windows.Controls.DockPanel]::SetDock($btn, 'Right'); [void]$d.Children.Add($btn)
    }
    if ($Word -and -not $Button) {
        $w = New-Object Windows.Controls.TextBlock
        $w.Text = $Word; $w.Foreground = Get-Brush $Color; $w.Margin = '10,0,0,0'; $w.VerticalAlignment = 'Top'
        [Windows.Controls.DockPanel]::SetDock($w, 'Right'); [void]$d.Children.Add($w)
    }
    $s = New-Object Windows.Controls.StackPanel
    $t = New-Object Windows.Controls.TextBlock
    $t.Text = $Label; $t.TextWrapping = 'Wrap'; [void]$s.Children.Add($t)
    if ($Note) {
        $x = New-Object Windows.Controls.TextBlock
        $x.Text = $Note; $x.Foreground = Get-Brush $Dim; $x.FontSize = 12.5; $x.TextWrapping = 'Wrap'; [void]$s.Children.Add($x)
    }
    [void]$d.Children.Add($s); $b.Child = $d; [void]$ui.Rows.Children.Add($b)
}

$names = @{ python = 'Python'; tools = 'Tools'; files = 'Relay''s files'; plan = 'Claude plan'; activation = 'Activation'; server = 'Relay in the background'
    hooks = 'Claude Code'; plugins = 'Plugins'; extension = 'Browser extension'; profile = 'Profile text in Claude' }
$good = @{ plan = 'Signed in'; activation = 'Activated'; server = 'Running'; hooks = 'Connected'; extension = 'Added'; profile = 'Saved'; tools = 'Installed'; plugins = 'Installed'; python = 'Installed'; files = 'Complete'; terminal = 'Ready'; claudecode = 'Up to date' }
$script:showDone = $false     # finished rows are folded into one line until he asks for them
function Test-DeskHelper {
    try { $m = [Threading.Mutex]::OpenExisting('Local\RelayDeskHelper'); $m.Dispose(); return $true } catch { return $false }
}
function Show-Rows {
    $ui.Rows.Children.Clear()
    if (-not $script:checks) { return }
    $done = 0
    foreach ($c in $script:checks) {
        if (-not $HasUpdates -and $c.id -in 'activation', 'profile') { continue }
        if ($c.id -eq 'freemodels') { continue }      # the Free models card above shows it
        if (([string]$c.id).StartsWith('extension-')) { continue }   # the Browsers card shows each browser and profile
        $label = $names[[string]$c.id]; if (-not $label) { $label = [string]$c.label }
        if ($c.status -eq 'OK') { $done++; if ($script:showDone) { Add-Row $c.id $label $good[[string]$c.id] $Green '' '' }; continue }
        $note = ([string]$c.note); if ($note) { $note = $note.Substring(0, 1).ToUpper() + $note.Substring(1) }
        $button = ''
        if ($c.status -eq 'NOT YET') {
            if ($c.id -eq 'plan' -and $script:planSigns) { }
            elseif ($c.id -in 'plan', 'extension', 'profile' -or ($c.id -eq 'activation' -and $script:state -ne 'lapsed')) { $button = 'Fix' }
            elseif ($c.id -eq 'server') { $button = 'Start' }
            elseif ($c.fix) { $note = $note.TrimEnd('.') + '. ' + $c.fix }
        }
        Add-Row $c.id $label $(if ($c.status -eq 'NOT TESTED') { 'Not tested' } else { 'Not yet' }) $(if ($c.status -eq 'NOT TESTED') { $Dim } else { $Warn }) $note $button
    }
    if (-not (Test-PartOn 'desk')) { }      # the desktop app chip was not chosen: no row for it
    elseif (Test-DeskHelper) { $done++; if ($script:showDone) { Add-Row 'desk' 'Desktop app' 'Running' $Green '' '' } }
    else { Add-Row 'desk' 'Desktop app' '' $Warn 'The part that shows model choices in the Claude app is not running.' 'Start' }
    if ($done) { Add-Row 'done' "$done ready" '' $Green '' $(if ($script:showDone) { 'Hide' } else { 'Show' }) }
}
function Test-PartOn([string]$Id) {
    $p = @($script:parts | Where-Object { $_ -and $_.id -eq $Id })
    return (-not $p.Count) -or [bool]$p[0].on      # not listed (an older checker): as before, there
}
function Show-PartRows {
    $ui.PartRows.Children.Clear()
    $list = @($script:parts | Where-Object { $_ })
    if (-not $list.Count -or -not (Test-Path -LiteralPath $PartsTool)) { $ui.PartsBox.Visibility = 'Collapsed'; return }
    $ui.PartsBox.Visibility = 'Visible'
    foreach ($p in $list) {
        $b = New-Object Windows.Controls.Border
        $b.BorderBrush = Get-Brush '#1c2640'; $b.BorderThickness = '0,1,0,0'; $b.Padding = '2,9'
        $d = New-Object Windows.Controls.DockPanel
        $btn = New-Object Windows.Controls.Button
        $btn.Content = $(if ($p.on) { 'Remove' } else { 'Add' }); $btn.Tag = [string]$p.id; $btn.Padding = '12,3'; $btn.Margin = '10,0,0,0'
        $btn.IsEnabled = -not $script:jobs.ContainsKey('part')
        [Windows.Automation.AutomationProperties]::SetName($btn, $btn.Content + ' ' + [string]$p.name)
        $btn.Add_Click({ param($s) Invoke-Part ([string]$s.Tag) })
        [Windows.Controls.DockPanel]::SetDock($btn, 'Right'); [void]$d.Children.Add($btn)
        $w = New-Object Windows.Controls.TextBlock
        $w.Text = $(if ($p.on) { 'Installed' } else { 'Not installed' }); $w.Foreground = Get-Brush $(if ($p.on) { $Green } else { $Dim })
        $w.Margin = '10,0,0,0'; $w.VerticalAlignment = 'Top'
        [Windows.Controls.DockPanel]::SetDock($w, 'Right'); [void]$d.Children.Add($w)
        $s = New-Object Windows.Controls.StackPanel
        $t = New-Object Windows.Controls.TextBlock; $t.Text = [string]$p.name; $t.TextWrapping = 'Wrap'; [void]$s.Children.Add($t)
        $x = New-Object Windows.Controls.TextBlock
        $x.Text = [string]$p.plain; $x.Foreground = Get-Brush $Dim; $x.FontSize = 12.5; $x.TextWrapping = 'Wrap'; [void]$s.Children.Add($x)
        [void]$d.Children.Add($s); $b.Child = $d; [void]$ui.PartRows.Children.Add($b)
    }
}
function Show-All { Show-Status; Show-Rows; Show-PartRows }

# ---- how picks are made: asked of the running server, on the port in its config, in a hidden process
$script:planOn = $false; $script:planAt = $null; $script:planAsk = ''; $script:planState = ''; $script:planSigns = $false
$PlanSnippet = "import sys,json,urllib.request as u;sys.path.insert(0,sys.argv[1]);import config_file;" +
    "a='http://127.0.0.1:%d/api/'%int((config_file.load(sys.argv[1],False).get('server')or{}).get('port')or(8765));o=u.build_opener(u.ProxyHandler({}));" +
    "len(sys.argv)>2and(o.open(u.Request(a+(sys.argv[2]=='signin'and'signin'or'plan'),json.dumps(dict(on=sys.argv[2]=='on')).encode(),{'Content-Type':'application/json'}),timeout=10));" +
    "print(json.dumps(json.load(o.open(a+'status?account=1',timeout=20)).get('plan')))"     # no double quotes: ConvertTo-Args would not protect them
function Show-Plan([string]$Text) {
    $p = $null; try { $p = $Text | ConvertFrom-Json } catch { }
    if ($null -eq $p -or $null -eq $p.on) { $ui.PlanCard.Visibility = 'Collapsed'; return }
    $script:planOn = [bool]$p.on; $script:planAsk = [string]$p.ask
    $line = [string]$p.text; $again = 30      # the words are the server's (plan_calls.status)
    $color = $(if (-not $p.on -or $p.state -in 'paused', 'starting') { $Dim } elseif ($p.state -eq 'ready') { $Green } else { $Warn })
    if ($p.on -and $p.state -eq 'starting') { $again = 3 }
    $ui.PlanLine.Text = $line; $ui.PlanDot.Fill = Get-Brush $color
    $ui.PlanSwitch.Content = $(if ($p.on) { 'Use API key' } else { 'Use my plan' })
    $ui.PlanSwitch.IsEnabled = -not (Test-Paused)
    $ui.PlanSwitch.Visibility = $(if ($p.has_key -or -not $p.on) { 'Visible' } else { 'Collapsed' })
    $ui.PlanWho.Text = [string]$p.email
    $ui.PlanSign.Content = [string]$p.button; $ui.PlanSign.Visibility = $(if ($p.button) { 'Visible' } else { 'Collapsed' })
    $ui.PlanSign.IsEnabled = -not (Test-Paused)
    $ui.PlanAccount.Visibility = $(if ($p.button -or $p.email) { 'Visible' } else { 'Collapsed' })
    $ui.PlanCard.Visibility = 'Visible'
    # the plan row has no Fix beside this card's own sign-in button (two sign-in windows)
    if ($script:planSigns -ne [bool]$p.button) { $script:planSigns = [bool]$p.button; Show-Rows }
    # just signed in: the top and the rows still hold the old check
    if ($p.state -eq 'ready' -and $script:planState -and $script:planState -ne 'ready') { Start-Checks }
    $script:planState = [string]$p.state
    if (-not $Shot) { $script:planAt = [DateTime]::Now.AddSeconds($again) }
}
function Start-Plan {
    if ($script:jobs.ContainsKey('plan') -or -not (Test-Path -LiteralPath (Join-Path $Root 'config_file.py'))) { return }
    try {
        Start-Job2 'plan' (Get-Python) @('-I', '-c', $PlanSnippet, $Root) {
            param($Text, $Code)
            Show-Plan $(if ($Code -eq 0) { $Text } else { '' })
        }
    } catch { Show-Plan '' }
}
function Invoke-PlanSwitch {
    if ($script:jobs.ContainsKey('planset')) { return }
    $ui.PlanSwitch.IsEnabled = $false
    try {
        Start-Job2 'planset' (Get-Python) @('-I', '-c', $PlanSnippet, $Root, $(if ($script:planOn) { 'off' } else { 'on' })) {
            param($Text, $Code)
            if ($Code -eq 0) { Show-Plan $Text; Start-Checks } else { $ui.PlanLine.Text = 'Could not switch. Try again.'; $ui.PlanSwitch.IsEnabled = $true }
        }
    } catch { $ui.PlanLine.Text = 'Could not switch. Try again.'; $ui.PlanSwitch.IsEnabled = $true }
}

function Invoke-SignIn {
    if ($script:jobs.ContainsKey('planset')) { return }
    if ($script:planAsk -and -not $Shot -and [Windows.MessageBox]::Show($win, $script:planAsk, 'Relay', 'YesNo', 'Question') -ne 'Yes') { return }
    $ui.PlanSign.IsEnabled = $false
    try {
        Start-Job2 'planset' (Get-Python) @('-I', '-c', $PlanSnippet, $Root, 'signin') {
            param($Text, $Code)
            if ($Code -eq 0) { Show-Plan $Text } else { $ui.PlanLine.Text = 'Could not open the sign-in. Try again.'; $ui.PlanSign.IsEnabled = $true }
        }
    } catch { $ui.PlanLine.Text = 'Could not open the sign-in. Try again.'; $ui.PlanSign.IsEnabled = $true }
}

# ---- what starts with the computer (rule 282): startup_app.py's own line and button. "Not now" lasts until the window is opened again.
$script:startHidden = $false; $script:startAsked = $false
function Show-Start([string]$Text, [bool]$Pressed) {
    $s = $null; try { $s = $Text | ConvertFrom-Json } catch { }
    if ($script:startHidden) { return }
    if ($null -eq $s) { if ($Pressed) { $ui.StartLine.Text = 'Could not switch it on. Try again.' }; return }
    if ($Pressed) { $script:startAsked = $true }
    if (-not $s.line) {      # nothing is off: say so only to someone who was shown the line, and at the next look the card goes
        $script:startAsked = $false
        if ($ui.StartFix.Visibility -ne 'Visible') { $ui.StartCard.Visibility = 'Collapsed' }
        else { $ui.StartLine.Text = 'Done.'; $ui.StartFix.Visibility = 'Collapsed'; $ui.StartLater.Content = 'Close' }
        return
    }
    if ($Pressed -or -not $script:startAsked) {
        $ui.StartLine.Text = [string]$s.line
        if ($s.button) { $ui.StartFix.Content = [string]$s.button }
        $done = [bool]$s.done
        $ui.StartFix.Visibility = $(if ($done) { 'Collapsed' } else { 'Visible' }); $ui.StartLater.Content = $(if ($done) { 'Close' } else { 'Not now' })
        $ui.StartCard.Visibility = 'Visible'
    }
}
function Start-Start([bool]$Click) {
    $file = Join-Path $Root 'startup_app.py'
    $name = 'startup'; $list = @('-I', $file, '--json')
    $done = { param($Text, $Code) Show-Start $(if ($Code -eq 0) { $Text } else { '' }) $false }
    if ($Click) {      # its own job: a look that is running does not swallow the click
        $name = 'startupset'; $list += 'on', '--asked'
        $done = { param($Text, $Code) $ui.StartFix.IsEnabled = $true; Show-Start $(if ($Code -eq 0) { $Text } else { '' }) $true }
    }
    if ($script:jobs.ContainsKey($name) -or -not (Test-Path -LiteralPath $file)) { return }
    if ($Click) { $ui.StartFix.IsEnabled = $false }
    try { Start-Job2 $name (Get-Python) $list $done } catch { & $done '' 1 }
}

# ---- what the buttons do
$script:quiet = $false; $script:checksRaw = ''
function Start-Checks([bool]$Quiet) {      # Quiet: the window's own look (Invoke-Refresh). It says nothing and starts nothing
    if ($Quiet -and ($script:later -or $script:jobs.ContainsKey('checks'))) { return }
    if (-not $Quiet) { $ui.Again.IsEnabled = $false; $ui.SetupNote.Text = 'Checking...' }
    if ($script:jobs.ContainsKey('checks')) {
        if ($script:quiet) { $script:later = [DateTime]::Now }      # a quiet look is running: look again right after it
        return
    }
    $script:quiet = $Quiet; $script:checked = [DateTime]::Now
    $file = Join-Path $Temp 'checks.json'
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    $list = @($Checker, '-Target', $Root, '-Json', $file)
    Start-PowerShellFile 'checks' $list {
        try {
            $raw = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Temp 'checks.json')
            $all = $raw | ConvertFrom-Json; $raw += Test-DeskHelper
            if ($script:quiet -and ($raw -ceq $script:checksRaw -or $script:later)) { return }      # the rows are not drawn again under the mouse
            $script:checksRaw = $raw
            $script:checks = @($all.checks)
            $script:parts = $(if ($all.parts) { @($all.parts) } else { $null })
            $left = @($script:checks | Where-Object { $_ -and $_.status -eq 'NOT YET' -and ($HasUpdates -or $_.id -notin 'activation', 'profile') }).Count
            $ui.SetupNote.Text = $(if ($left) { "$left left to set up." } else { 'Everything is installed.' })
        } catch { if ($script:quiet) { return }; $ui.SetupNote.Text = 'The checks did not finish. Press Check again.' }
        $ui.Again.IsEnabled = $true
        Show-All
        if ($script:quiet) { return }
        Start-Plan      # the server answers by now, or the card stays hidden
        # Windows runs the Startup shortcuts last, often minutes after sign-in: a window opened before then starts
        # the server itself (a second copy refuses its port), then looks again every 10 s for 2 minutes.
        if ($script:action -eq 'start') {
            if (-not $script:autoStarted) { $script:autoStarted = $true; Start-Parts }
            elseif (-not $Shot -and $script:polls -lt 12) { $script:polls++; $script:later = [DateTime]::Now.AddSeconds(10) }
        }
    }
}
function Start-Version {
    if (-not $HasUpdates -or $script:jobs.ContainsKey('version')) { return }
    Start-Job2 'version' (Get-Python) @('-I', (Join-Path $Root 'updater.py'), '--status', '--data', $Data) {
        param($Text)
        try {
            $v = $Text.Trim() | ConvertFrom-Json
            $script:state = [string]$v.state; $script:newer = [string]$v.newer
            $have = $(if ($v.version) { [string]$v.version } else { '' })
            if ($v.newer) { $ui.Version.Text = "Version $($v.newer) is ready"; Show-Text $ui.VersionNote $(if ($have) { "You have $have" }) }
            else {
                $ui.Version.Text = $(if ($have) { "Version $have" } else { 'Relay' })
                Show-Text $ui.VersionNote $(if ($v.asked) { 'You have the newest version.' } else { 'Could not check for updates just now.' })
            }
        } catch { $ui.Version.Text = 'Could not look for updates'; Show-Text $ui.VersionNote 'Press Check again.' }
        $ui.Update.Visibility = $(if ($script:newer -and $script:state -eq 'ok') { 'Visible' } else { 'Collapsed' })
        Show-All
        $script:admin = $v.admin     # only the owner's own invite gets this; anyone else's window has no such keys
        if ($script:admin -and -not $script:adminKeys) {
            $script:adminKeys = $true
            $win.Add_PreviewKeyDown({
                    param($s, $e)
                    $key = $(if ($e.Key -eq 'System') { $e.SystemKey } else { $e.Key })      # with Alt held the letter is here
                    if (Test-AdminKeys $key ([Windows.Input.Keyboard]::Modifiers)) { $e.Handled = $true; Open-Admin }
                })
        }
        Show-Admin
    }
}
# ---- admin mode (rule 288): the password goes to admin.py on standard input, never on a command line or into a file
$script:admin = $null; $script:adminKeys = $false; $script:adminOpen = $false
function Test-AdminKeys($Key, $Held) { return $Key -eq 'R' -and [int]$Held -eq 7 }     # Alt 1 + Ctrl 2 + Shift 4: WPF cannot read the names from one text
function Open-Admin { if ($script:adminKeys) { $script:adminOpen = $true; Show-Admin; $ui.AdminCard.BringIntoView(); [void]$ui.AdminPass.Focus() } }
function Show-Admin {
    $a = $script:admin
    if (-not $a -or -not $script:adminOpen) { $ui.AdminCard.Visibility = 'Collapsed'; return }
    $ui.AdminCard.Visibility = 'Visible'
    $ui.AdminAsk.Visibility = $(if ($a.on) { 'Collapsed' } else { 'Visible' })
    $ui.AdminOn.Visibility = $(if ($a.on) { 'Visible' } else { 'Collapsed' })
    $ui.AdminPassLabel.Text = $(if ($a.password) { 'Password' } else { 'Choose a password' })
    $ui.AdminAgain.Visibility = $(if ($a.password) { 'Collapsed' } else { 'Visible' })
    $ui.AdminParts.Children.Clear()
    foreach ($p in @($a.parts | Where-Object { $_ })) {
        $t = New-Object Windows.Controls.TextBlock; $t.FontSize = 13
        $t.Text = [string]$p.name + $(if ($p.on) { ': on' } else { ': off' })
        [void]$ui.AdminParts.Children.Add($t)
    }
    $ui.AdminLink.Visibility = $(if ($a.link -like 'https://*') { 'Visible' } else { 'Collapsed' })
}
function Show-AdminProgress([string]$Text) {     # admin.py's lines: "##40" moves the bar, anything else is said
    $lines = @($Text -split "`r?`n" | Where-Object { $_ })
    $done = @($lines | Where-Object { $_ -match '^##\d+$' } | Select-Object -Last 1)
    if ($done) { $ui.AdminBar.Visibility = 'Visible'; $ui.AdminBar.Value = [int]$done[0].Substring(2) }
    $say = @($lines | Where-Object { $_ -notlike '##*' } | Select-Object -Last 1)
    if ($say) { Show-Text $ui.AdminNote ([string]$say[0]) }
}
function Invoke-Admin([string]$What) {
    if ($script:jobs.ContainsKey('admin')) { return }
    $out = Join-Path $Temp 'admin.out'
    Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
    $i = New-Object Diagnostics.ProcessStartInfo
    $i.FileName = Get-Python
    $i.Arguments = ConvertTo-Args @('-I', (Join-Path $Root 'admin.py'), $What, '--data', $Data, '--log', $out)
    $i.UseShellExecute = $false; $i.CreateNoWindow = $true; $i.RedirectStandardInput = $true; $i.WorkingDirectory = $env:WINDIR
    $ui.AdminGo.IsEnabled = $false; $ui.AdminOff.IsEnabled = $false; Show-Text $ui.AdminNote ''
    try {
        $p = [Diagnostics.Process]::Start($i)
        $bytes = [Text.Encoding]::UTF8.GetBytes($ui.AdminPass.Password + "`n" + $ui.AdminPass2.Password + "`n")
        $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $p.StandardInput.Close()
        $script:jobs['admin'] = @{ P = $p; Out = $out; Done = { param($Text, $Code) Complete-Admin $Text $Code } }
    } catch { $ui.AdminGo.IsEnabled = $true; $ui.AdminOff.IsEnabled = $true; Show-Text $ui.AdminNote 'Could not start. Try again.' }
}
function Complete-Admin([string]$Text, [int]$Code) {
    Show-AdminProgress $Text
    $ui.AdminGo.IsEnabled = $true; $ui.AdminOff.IsEnabled = $true; $ui.AdminBar.Visibility = 'Collapsed'
    if ($Code -eq 3) { $ui.AdminGo.Content = 'Try again'; return }     # the password stays in its box for one more press
    $ui.AdminGo.Content = 'Unlock'; $ui.AdminPass.Password = ''; $ui.AdminPass2.Password = ''
    if ($Code -eq 0) { Restart-Relay; Start-Version }
}
function Restart-Relay {      # what runs from this folder holds the old files: stop it, then start what is there now
    if (-not $Shot) {
        $mine = $Root + '\'
        Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($mine, [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }
    Start-Parts
}
function Start-Parts {
    # No VBScript (10 Dec 2026): the server runs under pythonw.exe, the desk helper under powershell.exe, both hidden.
    $server = Join-Path $Root 'server.py'
    if (Test-Path -LiteralPath $server) {
        Start-Process -FilePath (Get-Pythonw) -ArgumentList ('"' + $server + '" --no-browser') -WorkingDirectory $Root -WindowStyle Hidden
    }
    $desk = Join-Path $Root 'deskhelper\DeskHelper.ps1'
    $noDesk = $false     # a friend who did not choose the desktop app chip
    try { $noDesk = (Get-Content -Raw -LiteralPath (Join-Path $Data 'parts.json') | ConvertFrom-Json).parts.desk -eq $false } catch { }
    if ((Test-Path -LiteralPath $desk) -and -not $noDesk) {
        Start-Process -FilePath (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe') -WindowStyle Hidden -WorkingDirectory $Root `
            -ArgumentList ('-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $desk + '" -NoAuto')
    }
    $watch = Join-Path $Root 'gamewatch.py'     # only where it is installed; a second copy ends itself
    if (Test-Path -LiteralPath $watch) { Start-Process -FilePath (Get-Pythonw) -ArgumentList ('"' + $watch + '"') -WorkingDirectory $Root -WindowStyle Hidden }
    $ui.SetupNote.Text = 'Starting...'
    $script:later = [DateTime]::Now.AddSeconds(6)
}
function Open-Console([string]$Exe, [string[]]$List) {
    # a normal console the person types in; the list is read again when it closes
    $p = Start-Process -FilePath $Exe -ArgumentList (ConvertTo-Args $List) -PassThru -WorkingDirectory $env:WINDIR
    [void]$p.Handle
    $script:jobs['console'] = @{ P = $p; Out = ''; Done = { Start-Checks; Start-Version } }
}
function Invoke-Fix([string]$Id) {
    if ($Id -eq 'done') { $script:showDone = -not $script:showDone; Show-Rows; return }
    if ($Id -in 'server', 'desk') { Start-Parts; return }
    if ($script:jobs.ContainsKey('console')) { $ui.SetupNote.Text = 'Finish the step in the other window first.'; return }
    Open-Console 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $Checker, '-Target', $Root, '-Only', $Id)
}
function Invoke-Part([string]$Id) {
    # Add or Remove one part: Relay-Parts.ps1 in a hidden process; its lines say what it did.
    if ($script:jobs.ContainsKey('part') -or -not (Test-Path -LiteralPath $PartsTool)) { return }
    $p = @($script:parts | Where-Object { $_ -and $_.id -eq $Id })[0]
    if (-not $p) { return }
    $remove = [bool]$p.on
    if ($remove -and -not $Shot) {
        $ask = 'Remove ' + $p.name + '?' + [Environment]::NewLine + [Environment]::NewLine + $p.plain + '.' + [Environment]::NewLine +
            'Relay itself keeps working, and you can add it back here.'
        if ([Windows.MessageBox]::Show($win, $ask, 'Relay', 'YesNo', 'Question') -ne 'Yes') { return }
    }
    Show-Text $ui.PartsNote $(if ($remove) { 'Removing ' + $p.name + '...' } else { 'Adding ' + $p.name + '...' })
    $script:partJob = @{ Id = $Id; Remove = $remove }     # the done block runs later, from the timer: it reads these
    Start-PowerShellFile 'part' @($PartsTool, '-Target', $Root, $(if ($remove) { '-Remove' } else { '-Add' }), $Id) {
        param($Text, $Code)
        $lines = @($Text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -and $_ -notmatch '^(Adding|Removing) ' })
        if ($lines.Count -gt 6) { $lines = @($lines | Select-Object -Last 6) }
        $note = ($lines -join [Environment]::NewLine)
        if (-not $note) { $note = $(if ($Code -eq 0) { 'Done.' } else { 'That did not finish. Press the button again.' }) }
        Show-Text $ui.PartsNote $note
        Start-Checks
        if ($Code -eq 0 -and -not $script:partJob.Remove -and $script:partJob.Id -eq 'browser') { Invoke-Fix 'extension' }   # the steps in the browser, one click at a time
    }
    Show-PartRows       # the buttons wait while it runs
}
function Invoke-Power {
    switch ($script:action) {
        'toggle' {
            $ui.Power.IsEnabled = $false
            Start-Job2 'pause' (Get-Python) @('-I', '-c', 'import sys;sys.path.insert(0,sys.argv[1]);import pause;pause.toggle(sys.argv[2])', $Root, $Data) {
                $ui.Power.IsEnabled = $true; Show-Status
                if (-not (Test-Paused)) { Start-Checks }
            }
        }
        'start' { Start-Parts }
        'activate' { Invoke-Fix 'activation' }
    }
}
function Invoke-Update {
    $script:updating = $true
    $ui.Update.IsEnabled = $false; $ui.Again.IsEnabled = $false
    $ui.Lines.Text = ''; $ui.Lines.Visibility = 'Visible'
    $ui.VersionNote.Foreground = Get-Brush $Dim; $ui.VersionNote.FontWeight = 'Normal'
    $ui.Version.Text = "Updating to version $script:newer..."; Show-Text $ui.VersionNote 'This takes one to three minutes.'
    Show-Status
    Start-Job2 'update' (Get-Python) @('-I', '-u', (Join-Path $Root 'updater.py'), '--data', $Data) {
        param($Text, $Code)
        $script:updating = $false
        $ui.Lines.Text = (@($Text -split "`r?`n" | Where-Object { $_ -notmatch '^\s*EXTENSION:' }) -join "`r`n"); $ui.Lines.ScrollToEnd()
        $ui.Update.IsEnabled = $true
        if ($Code -eq 0) {
            $ui.Update.Visibility = 'Collapsed'
            $ui.Version.Text = "Updated to version $script:newer"; $script:newer = ''
            # the installer's last line says whether the browser runs the new extension (ext_version.py, 4 Dec 2026);
            # it has already shown a message box with the steps when a reload is needed
            $ext = $(if ($Text -match 'EXTENSION:\s*([a-z_]+)') { $Matches[1] } else { '' })
            switch ($ext) {
                'needs_reload' {
                    $ui.VersionNote.Foreground = Get-Brush '#ff4d4d'; $ui.VersionNote.FontWeight = 'Bold'
                    Show-Text $ui.VersionNote ('ACTION NEEDED: your browser still runs the old Relay extension. Open brave://extensions ' +
                        '(or chrome://extensions), press the reload arrow on Relay model picker, then reload any claude.ai tab.')
                }
                'reloaded' { Show-Text $ui.VersionNote 'The browser extension reloaded itself to the new version.' }
                'browser_closed' { Show-Text $ui.VersionNote 'The browser extension starts with the new version when you open your browser.' }
                'not_used' { Show-Text $ui.VersionNote '' }
                default { Show-Text $ui.VersionNote 'If you use the browser extension, reload it once on your browser''s extensions page.' }
            }
        } else { $ui.Version.Text = 'The update did not finish'; Show-Text $ui.VersionNote 'The lines below say why. Press Update to try again.' }
        if ($Code -eq 0 -and $script:admin -and $script:admin.on) { Restart-Relay }
        Start-Checks
    }
}
function Open-Memory {
    # chatsearch_bridge._command() finds Chat Search (exit 3 here: not installed); `page open` starts the read-only page
    # 'Relay Memory' if needed and opens the browser. Exit 0 prints its address, exit 1 means it did not start.
    # Output goes straight to the job's file (no pipe), so a page server left running cannot hold this process.
    if ($script:jobs.ContainsKey('memory') -or -not (Test-Path -LiteralPath $Bridge)) { return }
    $ui.Memory.IsEnabled = $false
    Show-Text $ui.MemoryNote 'Opening Relay Memory...'
    # no spaces and no double quotes in the snippet: ConvertTo-Args would not protect them
    $py = "import sys,subprocess as s;sys.path.insert(0,sys.argv[1]);import chatsearch_bridge as b;c=b._command();c or sys.exit(3);" +
        "sys.stdout.flush();sys.exit(s.run(c+['page','open'],stdin=s.DEVNULL,creationflags=0x08000000).returncode)"
    $done = {
        param($Text, $Code)
        $ui.Memory.IsEnabled = $true
        $line = @($Text -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)[0]
        if ($Code -eq 0) { Show-Text $ui.MemoryNote $(if ($line) { ([string]$line).Trim() } else { 'Relay Memory was not opened' }) }
        elseif ($Code -eq 3) { Show-Text $ui.MemoryNote 'Relay Memory is not installed on this PC yet' }
        else { Show-Text $ui.MemoryNote 'Relay Memory did not start' }
    }
    try { Start-Job2 'memory' (Get-Python) @('-c', $py, $Root) $done }
    catch { & $done '' 1 }
}
# ---- Browsers (13 Dec 2026): one row per browser profile (browsers.py list), each with its own Add button. A browser cannot take an
# unpacked extension silently, so Add copies the extension folder's path, starts that browser on that profile with its extensions
# page open (browsers.py add) and shows the same short steps the installer shows. Relay names the install from the first hello
# that follows. Profile names stay in this window.
$BrowsersTool = Join-Path $Root 'browsers.py'
$script:browsersRaw = $null
function Show-Browsers([string]$Text) {
    if ($Text -ceq $script:browsersRaw) { return }
    $script:browsersRaw = $Text
    $ui.BrowserRows.Children.Clear()
    $rows = @()
    try { if ($Text) { $rows = @(($Text | ConvertFrom-Json)) } } catch { $rows = @() }   # two brackets: PowerShell 5 gives a list as one thing
    if (-not $rows.Count) { $ui.BrowsersCard.Visibility = 'Collapsed'; return }
    $ui.BrowsersCard.Visibility = 'Visible'
    foreach ($b in $rows) {
        foreach ($p in @($b.profiles)) {
            $d = New-Object Windows.Controls.DockPanel
            $d.Margin = '0,6,0,0'
            $label = [string]$b.name
            if (@($b.profiles).Count -gt 1 -or [string]$p.name -ne 'Default') { $label += ' - ' + [string]$p.name }
            $btn = New-Object Windows.Controls.Button
            $btn.Content = $(if ($p.state -eq 'seen') { 'Add again' } else { 'Add' }); $btn.Tag = ([string]$b.id + '|' + [string]$p.folder); $btn.Padding = '12,3'; $btn.Margin = '10,0,0,0'
            [Windows.Automation.AutomationProperties]::SetName($btn, 'Add Relay to ' + $label)
            $btn.Add_Click({ param($s) Invoke-BrowserAdd ([string]$s.Tag) })
            [Windows.Controls.DockPanel]::SetDock($btn, 'Right'); [void]$d.Children.Add($btn)
            $w = New-Object Windows.Controls.TextBlock
            $w.Text = $(if ($p.state -eq 'seen') { 'Added' } else { 'Not yet' }); $w.Foreground = Get-Brush $(if ($p.state -eq 'seen') { $Green } else { $Dim })
            $w.Margin = '10,0,0,0'; $w.VerticalAlignment = 'Center'
            [Windows.Controls.DockPanel]::SetDock($w, 'Right'); [void]$d.Children.Add($w)
            $t = New-Object Windows.Controls.TextBlock
            $t.Text = $label; $t.TextWrapping = 'Wrap'; $t.VerticalAlignment = 'Center'; [void]$d.Children.Add($t)
            [void]$ui.BrowserRows.Children.Add($d)
        }
        if ([int]$b.other -gt 0) {
            $x = New-Object Windows.Controls.TextBlock
            $x.Text = [string]$b.name + ': ' + [int]$b.other + ' more profile(s) also have Relay. This window cannot tell which.'
            $x.Foreground = Get-Brush $Dim; $x.FontSize = 12.5; $x.TextWrapping = 'Wrap'; $x.Margin = '0,4,0,0'; [void]$ui.BrowserRows.Children.Add($x)
        }
    }
}
function Start-Browsers {
    if (-not (Test-Path -LiteralPath $BrowsersTool) -or $script:jobs.ContainsKey('browsers')) { return }
    try {
        Start-Job2 'browsers' (Get-Python) @('-I', $BrowsersTool, 'list', '--json', '--relay', $Root) {
            param($Text, $Code)
            Show-Browsers $(if ($Code -eq 0) { $Text } else { '' })
        }
    } catch { Show-Browsers '' }
}
function Invoke-BrowserAdd([string]$Tag) {
    if ($script:jobs.ContainsKey('browseradd')) { return }
    $bits = $Tag -split '\|', 2
    if ($bits.Count -ne 2) { return }
    Show-Text $ui.BrowsersNote 'Opening the browser...'
    try {
        Start-Job2 'browseradd' (Get-Python) @('-I', $BrowsersTool, 'add', $bits[0], $bits[1], '--relay', $Root) {
            param($Text, $Code)
            $res = $null
            try { $res = $Text | ConvertFrom-Json } catch { }
            if ($res -and $res.ok) {
                Show-Text $ui.BrowsersNote ($(if ($res.copied) { 'The folder''s location is copied.' } else { 'The folder is: ' + $res.path }) + ' Do these steps in the browser window that opened:')
                $ui.BrowserSteps.Text = (@($res.steps | Select-Object -Skip 1) -join [Environment]::NewLine); $ui.BrowserSteps.Visibility = 'Visible'
            } else {
                Show-Text $ui.BrowsersNote $(if ($res -and $res.why) { [string]$res.why } else { 'The browser could not be opened.' })
                $ui.BrowserSteps.Visibility = 'Collapsed'
            }
        }
    } catch { Show-Text $ui.BrowsersNote 'The browser could not be opened.' }
}

# ---- Free models: the card shows On or Off and what went today. A friend's copy (13 Dec 2026, owner: friends may opt in
# with their own Groq key) reads and switches its own choice with `relay free status|on|off` (data\free_models.json:
# on only with a saved key); the owner's copy answers "owner's copy" there and keeps using `relay offload status|on|off`, as
# before. All run hidden. "Set it up" is the guided sign-up (28 Dec 2026, words from free_keys.py): it tests the key with one tiny free call and
# keeps it in the user variable its provider reads (Check-Relay.ps1 -Only freekey). The key goes to that hidden process in the
# environment variable RELAY_FREE_KEY_IN for the moment it starts: never on a command line, in a file or in a log.
$script:freeOn = $null
$script:freeCmd = 'free'       # 'offload' once `relay free status` says this is the owner's copy
$script:needsKey = ''         # Relay's own sentence when free models are on and no Groq key is there
$FreeSnippet = 'import sys;sys.path.insert(0,sys.argv[1]);import relay;sys.exit(relay._cli(sys.argv[2:]))'   # no spaces, no double quotes: ConvertTo-Args would not protect them
function Show-Free([string]$Text) {
    $m = [regex]::Match($Text, '(?im)^\s*Free (?:models|offload):\s*(ON|off)\b')
    if (-not $m.Success) {
        $script:freeOn = $null
        $ui.FreeState.Text = 'Not available'; $ui.FreeState.Foreground = Get-Brush $Dim
        Show-Text $ui.FreeNote 'Could not read the state. Press Check again.'
        $ui.FreeToggle.IsEnabled = $false
        return
    }
    $script:freeOn = ($m.Groups[1].Value -ceq 'ON')
    $keys = ([regex]::Matches($Text, '(?im)key present')).Count
    if ([regex]::IsMatch($Text, '(?im)^\s*Keys:\s*(?!none)\S')) { $keys = 1 }
    $today = [regex]::Match($Text, '(?i)Today (\d+) tasks?, ([\d,]+) tokens kept off Claude')
    $have = [regex]::IsMatch($Text, '(?im)^\s*Keys:.*\bGroq\b|^- Groq\b.*: key present')
    $ui.FreeKeyOpen.Content = $(if ($have) { 'Change the Groq key' } else { 'Set it up' })
    Show-Text $ui.FreeMoved $(if ($have) { '' } else { $script:needsKey })
    $ui.FreeState.Text = $(if ($script:freeOn) { 'On' } else { 'Off' })
    $ui.FreeState.Foreground = Get-Brush $(if ($script:freeOn) { $Green } else { $Dim })
    if (-not $script:freeOn -and $keys -eq 0 -and $script:freeCmd -eq 'free') { $note = 'Off. To use it, set up a free Groq key.' }
    elseif (-not $script:freeOn) { $note = 'Claude does the small jobs itself.' }
    elseif ($today.Success) { $note = 'Today: ' + $today.Groups[1].Value + ' tasks done free, saving Claude ' + $today.Groups[2].Value + ' tokens' }
    elseif ($keys -eq 0) { $note = 'It needs a free Groq key to work. Press Set it up.' }
    elseif ($script:freeCmd -eq 'free') { $note = 'Simple messages and small jobs can go to Groq. Private or sensitive text never leaves this PC.' }
    else { $note = 'Today: no count yet' }
    Show-Text $ui.FreeNote $note
    $ui.FreeToggle.Content = $(if ($script:freeOn) { 'Switch off' } else { 'Switch on' })
    $ui.FreeToggle.IsEnabled = $true
}
function Start-Free {
    if ($script:jobs.ContainsKey('free')) { return }
    try {
        Start-Job2 'free' (Get-Python) @('-I', '-c', $FreeSnippet, $Root, $script:freeCmd, 'status') {
            param($Text, $Code)
            if ($script:freeCmd -eq 'free') { $script:needsKey = [regex]::Match($Text, '(?im)^\s*Needs a Groq key:\s*(.*?)\s*Add one:').Groups[1].Value }
            if ($Code -eq 0 -and $script:freeCmd -eq 'free' -and $Text -match "(?im)^\s*Free models: owner's copy") {
                $script:freeCmd = 'offload'          # the owner's copy: config.json and data\offload.json decide, as before
                Start-Free
                return
            }
            Show-Free $(if ($Code -eq 0) { $Text } else { '' })
        }
    } catch { Show-Free '' }
}
function Invoke-FreeToggle {
    if ($null -eq $script:freeOn -or $script:jobs.ContainsKey('freetoggle')) { return }
    $word = $(if ($script:freeOn) { 'off' } else { 'on' })
    $ui.FreeToggle.IsEnabled = $false
    try {
        Start-Job2 'freetoggle' (Get-Python) @('-I', '-c', $FreeSnippet, $Root, $script:freeCmd, $word) {
            param($Text, $Code)
            if ($Code -ne 0 -and $Text) { Show-Text $ui.FreeNote (($Text -split "`n")[0]) }
            Start-Free        # the card shows what the state really is now
        }
    } catch { Start-Free }
}
# The guided sign-up: while its steps are open, and only then, a copied Groq key is taken by itself. Anything else that
# is copied is looked at and dropped at once: never kept, shown or written down.
$script:watchUntil = $null; $script:keySent = ''
$script:fakeClip = ''; $script:opened = @()      # tests only (-Shot): the real clipboard is never read, no page is opened
function Get-Copied { if ($Shot) { return $script:fakeClip }; try { return [string][Windows.Clipboard]::GetText() } catch { return '' } }
function Clear-Copied([string]$Key) {
    if ((Get-Copied).Trim() -cne $Key) { return }      # only when the clipboard still holds that key
    if ($Shot) { $script:fakeClip = ''; return }
    try { [Windows.Clipboard]::Clear() } catch { }
}
function Set-Guide([bool]$Open) {
    $script:keySent = ''
    if ($Open) {
        $ui.FreeKeyBox.Visibility = 'Visible'; $ui.FreeKeyOpen.Visibility = 'Collapsed'      # Skip brings it back
        $script:watchUntil = [DateTime]::Now.AddMinutes(10)
        Show-Text $ui.FreeKeyNote 'Waiting for the key you copy (10 minutes at most). Anything else you copy is ignored and never kept.'
    } else {
        $ui.FreeKeyBox.Visibility = 'Collapsed'; $ui.FreeKeyOpen.Visibility = 'Visible'
        $script:watchUntil = $null; $ui.FreeKey.Password = ''; Show-Text $ui.FreeKeyNote ''
    }
}
function Watch-Key {
    if (-not $script:watchUntil -or $script:jobs.ContainsKey('freekey')) { return }
    if ([DateTime]::Now -gt $script:watchUntil) {
        $script:watchUntil = $null
        Show-Text $ui.FreeKeyNote 'Relay stopped watching after 10 minutes. You can still paste the key below.'
        return
    }
    $t = (Get-Copied).Trim()
    if ($t -cnotmatch '\Agsk_[A-Za-z0-9]{20,}\z' -or $t -ceq $script:keySent) { return }
    $ui.FreeKey.Password = $t
    Invoke-FreeKeySave
}
function Enable-Free {
    # the key is saved: switch free models on, the same way the Switch on button does
    $failed = 'The key is saved. Press Switch on to use it.'
    try {
        Start-Job2 'freetoggle' (Get-Python) @('-I', '-c', $FreeSnippet, $Root, $script:freeCmd, 'on') {
            param($Text, $Code)
            Show-Text $ui.FreeKeyNote $(if ($Code -eq 0) { 'Done. Free models are on.' } else { 'The key is saved. Press Switch on to use it.' })
            Start-Free
        }
    } catch { Show-Text $ui.FreeKeyNote $failed; Start-Free }
}
function Invoke-FreeKeySave {
    if ($script:jobs.ContainsKey('freekey')) { return }
    $k = $ui.FreeKey.Password.Trim()
    if (-not $k) { Show-Text $ui.FreeKeyNote 'Paste a key first.'; return }
    if ($k -cnotlike 'gsk_*') { Show-Text $ui.FreeKeyNote 'This is not a Groq key. It starts with gsk. Nothing was sent.'; return }
    $script:keySent = $k
    $ui.FreeKey.Password = ''
    $ui.FreeKeySave.IsEnabled = $false; $ui.FreeSkip.IsEnabled = $false
    Show-Text $ui.FreeKeyNote 'Found a Groq key. Testing it with one tiny free call...'
    $env:RELAY_FREE_KEY_IN = $k
    try {
        Start-PowerShellFile 'freekey' @($Checker, '-Target', $Root, '-Only', 'freekey', '-Provider', 'groq') {
            param($Text, $Code)
            $ui.FreeKeySave.IsEnabled = $true; $ui.FreeSkip.IsEnabled = $true
            if ($Code -eq 0) {
                Clear-Copied $script:keySent
                $script:watchUntil = $null
                Enable-Free
                return
            }
            if ($Code -eq 4) { $ui.FreeKey.Password = $script:keySent }     # not tested: it stays in the box for one more press
            Show-Text $ui.FreeKeyNote $(switch ($Code) {
                    3 { 'Groq does not accept this key: it is wrong, cut short or deleted. Nothing was saved. Copy a new key.' }
                    4 { 'Could not test the key now (no internet, or Groq is busy). Nothing was saved. Press Test and save to try again.' }
                    default { 'The key was not saved.' }
                })
        }
    } catch { $ui.FreeKeySave.IsEnabled = $true; $ui.FreeSkip.IsEnabled = $true; Show-Text $ui.FreeKeyNote 'The key was not saved.' }
    finally { Remove-Item -LiteralPath 'Env:RELAY_FREE_KEY_IN' -ErrorAction SilentlyContinue; $k = $null }
}
$ui.PlanSwitch.Add_Click({ Invoke-PlanSwitch })
$ui.PlanSign.Add_Click({ Invoke-SignIn })
$ui.StartFix.Add_Click({ Start-Start $true })
$ui.StartLater.Add_Click({ $script:startHidden = $true; $ui.StartCard.Visibility = 'Collapsed' })
$ui.AdminGo.Add_Click({ Invoke-Admin 'unlock' })
$ui.AdminOff.Add_Click({ Invoke-Admin 'off' })
$ui.AdminLink.Add_Click({ Open-Page ([string]$script:admin.link) })
$ui.FreeToggle.Add_Click({ Invoke-FreeToggle })
$ui.FreeKeyOpen.Add_Click({ Set-Guide $true })
$ui.FreeSkip.Add_Click({ Set-Guide $false })
function Open-Page([string]$Page) { if ($Shot) { $script:opened += $Page } else { Start-Process $Page } }
$ui.FreeSignUp.Add_Click({ Open-Page 'https://console.groq.com/keys' })
$ui.Tour.Add_Click({ Open-Page 'http://127.0.0.1:8765/tour' })
$ui.FreeKeySave.Add_Click({ Invoke-FreeKeySave })
$ui.Memory.Add_Click({ Open-Memory })
$ui.Again.Add_Click({ Start-Checks; Start-Version; Start-Free; Start-Browsers })
$ui.Power.Add_Click({ Invoke-Power })
$ui.Update.Add_Click({ Invoke-Update })
$win.Add_Closing({ param($s, $e) if ($script:updating) { $e.Cancel = $true; $ui.VersionNote.Text = 'Please wait until the update has finished.' } })

$script:later = $null
$script:autoStarted = $false; $script:polls = 0
$script:shownPause = "$(Test-Paused) $(Test-Closed)"
# The window keeps every card up to date by itself (owner, 31 Dec 2026): the light looks every 5 s, the full check (about
# 6 s of work) every 30 s while the window is in front and every 2 minutes behind others, the version every 30 minutes.
# Coming back to the window, from Windows Settings or a browser, looks at everything at once.
$script:looked = $script:checked = $script:versioned = [DateTime]::Now
function Invoke-Refresh {
    if ($script:updating -or $win.WindowState -eq 'Minimized') { return }
    $now = [DateTime]::Now
    if (($now - $script:looked).TotalSeconds -ge 5) {
        $script:looked = $now
        if (-not $script:startHidden -and -not $script:jobs.ContainsKey('startupset')) { Start-Start $false }
        Start-Browsers
        if (-not ($script:jobs.ContainsKey('freetoggle') -or $script:jobs.ContainsKey('freekey'))) { Start-Free }
        if (-not $script:planAt) { Start-Plan }
    }
    if (($now - $script:checked).TotalSeconds -ge $(if ($win.IsActive) { 30 } else { 120 })) { Start-Checks $true }
    if (($now - $script:versioned).TotalMinutes -ge 30 -and -not $script:adminOpen) { $script:versioned = $now; Start-Version }
}
function Invoke-Tick {
    foreach ($name in @($script:jobs.Keys)) {
        $j = $script:jobs[$name]
        if ($name -eq 'update') {
            $t = Read-Shared $j.Out
            if ($t -and $t.Length -ne $ui.Lines.Text.Length) { $ui.Lines.Text = $t; $ui.Lines.ScrollToEnd() }
        }
        if ($name -eq 'admin') { Show-AdminProgress (Read-Shared $j.Out) }
        if (-not $j.P.HasExited) { continue }
        $script:jobs.Remove($name)
        $text = $(if ($j.Out) { Read-Shared $j.Out } else { '' })
        & $j.Done $text $j.P.ExitCode
    }
    if ($script:later -and [DateTime]::Now -gt $script:later) { $script:later = $null; Start-Checks }
    if ($script:planAt -and [DateTime]::Now -gt $script:planAt) { $script:planAt = $null; Start-Plan }
    if (-not $Shot) { Invoke-Refresh }
    Watch-Key
    $now = "$(Test-Paused) $(Test-Closed)"
    if ($now -ne $script:shownPause) { $script:shownPause = $now; Show-Status }   # paused or started from a chip
}
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(300)
$timer.Add_Tick({ try { Invoke-Tick } catch { $ui.SetupNote.Text = 'Something went wrong here: ' + $_.Exception.Message } })

Show-Status
if (Test-Closed) { Start-Parts }     # opening Relay starts all of it again; the server's start lifts "closed"
Start-Version
Start-Checks
Start-Plan
Start-Start $false
Start-Free
Start-Browsers
if (-not $Shot) {
    $win.Add_Activated({ $script:looked = $script:checked = [DateTime]::MinValue; $script:planAt = $null })
    $win.Add_ContentRendered({ $win.Topmost = $true; $win.Topmost = $false })     # after an update it opens by itself: never behind other windows
    $timer.Start()
    [void]$win.ShowDialog()
    $timer.Stop()
    Remove-Item -LiteralPath $Temp -Recurse -Force -ErrorAction SilentlyContinue
    exit 0
}

# ---- tests: no window on the screen
function Wait-Jobs { $end = [DateTime]::Now.AddSeconds(60); do { Invoke-Tick; Start-Sleep -Milliseconds 100 } while (($script:jobs.Count -or $script:later) -and [DateTime]::Now -lt $end) }
Wait-Jobs
if ($env:RELAY_TEST_FREE_KEY) { $ui.FreeKey.Password = $env:RELAY_TEST_FREE_KEY }    # tests only: what would be typed in the masked box
if ($env:RELAY_TEST_ADMIN_PASS) { $ui.AdminPass.Password = $env:RELAY_TEST_ADMIN_PASS; $ui.AdminPass2.Password = $env:RELAY_TEST_ADMIN_PASS }
foreach ($press1 in @($Press -split ',' | Where-Object { $_ })) {
    $b = $press1.TrimEnd('&')
    if ($b -like 'Clip:*') { $script:fakeClip = $b.Substring(5); Wait-Jobs; continue }     # tests only: what was just copied
    if ($b -eq 'AdminKeys') { if (Test-AdminKeys ([Windows.Input.Key]::R) ([Windows.Input.ModifierKeys]7)) { Open-Admin } }     # tests only: Ctrl+Alt+Shift+R as the key handler gets it
    elseif ($b -like 'Fix:*') { Invoke-Fix $b.Substring(4) } elseif ($b -like 'Part:*') { Invoke-Part $b.Substring(5) } elseif ($b -like 'Browser:*') { Invoke-BrowserAdd $b.Substring(8) } else { $ui[$b].RaiseEvent((New-Object Windows.RoutedEventArgs ([Windows.Controls.Primitives.ButtonBase]::ClickEvent))) }
    if ($b -eq $press1) { Wait-Jobs; continue }
    $end = [DateTime]::Now.AddSeconds(30)     # "Update&": only until the first lines are in
    while (-not $ui.Lines.Text -and -not $ui.AdminNote.Text -and [DateTime]::Now -lt $end) { Invoke-Tick; Start-Sleep -Milliseconds 100 }
}
$body = $ui.Body
$size = New-Object Windows.Size 424, ([double]::PositiveInfinity)
$win.Content.Content = $null
$page = New-Object Windows.Controls.Border
$page.Resources = $win.Resources; $page.Background = Get-Brush '#06080e'; $page.Child = $body
[Windows.Documents.TextElement]::SetForeground($page, (Get-Brush '#f4f6fc')); [Windows.Documents.TextElement]::SetFontFamily($page, 'Segoe UI'); [Windows.Documents.TextElement]::SetFontSize($page, 14)
$page.Measure($size); $page.Arrange((New-Object Windows.Rect $page.DesiredSize)); $page.UpdateLayout()
$bmp = New-Object Windows.Media.Imaging.RenderTargetBitmap ([int]$page.ActualWidth * 2), ([int]$page.ActualHeight * 2), 192, 192, ([Windows.Media.PixelFormats]::Pbgra32)
$bmp.Render($page)
$enc = New-Object Windows.Media.Imaging.PngBitmapEncoder
$enc.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bmp))
$fs = [IO.File]::Create($Shot); $enc.Save($fs); $fs.Dispose()
function Get-Texts($Node) {
    if ($Node -is [Windows.Controls.TextBlock]) { return $Node.Text }
    if ($Node -is [Windows.Controls.Button]) { return '[' + $Node.Content + ']' }
    foreach ($c in [Windows.LogicalTreeHelper]::GetChildren($Node)) { if ($c -is [Windows.UIElement] -and $c.Visibility -eq 'Visible') { Get-Texts $c } }
}
$out = @{ texts = @(Get-Texts $body); lines = $ui.Lines.Text; power = [string]$ui.Power.Content; action = $script:action; clip = $script:fakeClip; opened = @($script:opened); adminKeys = [bool]$script:adminKeys }
# contrast (WCAG): each text as drawn, on the solid colours behind it, with opacity counted
function Mix($Under, $Top, [double]$A) { return @(0..2 | ForEach-Object { $Under[$_] + ($Top[$_] - $Under[$_]) * $A }) }
function Paint($Under, $Brush) {
    if ($Brush -is [Windows.Media.GradientBrush]) { $c = $Brush.GradientStops[0].Color }
    elseif ($Brush -is [Windows.Media.SolidColorBrush]) { $c = $Brush.Color }
    else { return $Under }
    return Mix $Under @($c.R, $c.G, $c.B) ($c.A / 255 * $Brush.Opacity)
}
function Get-Light($Rgb) {
    $v = @($Rgb | ForEach-Object { $s = $_ / 255; if ($s -le 0.04045) { $s / 12.92 } else { [Math]::Pow(($s + 0.055) / 1.055, 2.4) } })
    return 0.2126 * $v[0] + 0.7152 * $v[1] + 0.0722 * $v[2]
}
function Add-Ratio([string]$What, [string]$State, $Fg, $Bg, $Fades) {
    for ($i = @($Fades).Count - 1; $i -ge 0; $i--) { $f = @($Fades)[$i]; $Fg = Mix $f.Under $Fg $f.A; $Bg = Mix $f.Under $Bg $f.A }
    $hi = Get-Light $Fg; $lo = Get-Light $Bg
    if ($lo -gt $hi) { $hi, $lo = $lo, $hi }
    $hex = { param($c) '#' + -join ($c | ForEach-Object { '{0:x2}' -f [int]$_ }) }
    [void]$script:contrast.Add(@{ what = $What; state = $State; ratio = [Math]::Floor(($hi + 0.05) / ($lo + 0.05) * 100) / 100
        fg = (& $hex $Fg); bg = (& $hex $Bg) })
}
function Measure-Text($Node, $Under, $Fades, [string]$State) {
    if ($Node -is [Windows.UIElement]) {
        if ($Node.Visibility -ne 'Visible') { return }
        if ($Node.Opacity -lt 1) { $Fades = @($Fades) + @{ A = $Node.Opacity; Under = $Under } }
    }
    if ($State -eq 'shown' -and $Node -is [Windows.Controls.Primitives.ButtonBase]) { [void]$script:pressable.Add(@{ Node = $Node; Under = $Under; Fades = $Fades }) }
    if ($Node -is [Windows.Controls.Primitives.TextBoxBase] -or $Node -is [Windows.Controls.PasswordBox]) {
        $bg = Paint $Under $Node.Background; $fg = Paint $bg $Node.Foreground
        $what = '<' + $Node.GetType().Name + ' ' + $Node.Name + '>'
        Add-Ratio $what $State $fg $bg $Fades
        if ($Node.SelectionBrush -is [Windows.Media.SolidColorBrush]) {
            $c = $Node.SelectionBrush.Color; $sel = @($c.R, $c.G, $c.B)
            Add-Ratio $what 'selected' (Mix $fg $sel $Node.SelectionOpacity) (Mix $bg $sel $Node.SelectionOpacity) $Fades
        }
        return
    }
    if ($Node -is [Windows.Controls.Border] -or $Node -is [Windows.Controls.Panel] -or $Node -is [Windows.Controls.TextBlock]) { $Under = Paint $Under $Node.Background }
    if ($Node -is [Windows.Controls.TextBlock]) { if ($Node.Text) { Add-Ratio $Node.Text $State (Paint $Under $Node.Foreground) $Under $Fades }; return }
    for ($i = 0; $i -lt [Windows.Media.VisualTreeHelper]::GetChildrenCount($Node); $i++) { Measure-Text ([Windows.Media.VisualTreeHelper]::GetChild($Node, $i)) $Under $Fades $State }
}
function Get-HoverSetters($Control) {
    $triggers = @(); if ($Control.Template) { $triggers += @($Control.Template.Triggers) }
    for ($s = $Control.Style; $s; $s = $s.BasedOn) { $triggers += @($s.Triggers) }
    foreach ($t in $triggers) { if ($t -is [Windows.Trigger] -and $t.Property.Name -eq 'IsMouseOver' -and $t.Value) { $t.Setters } }
}
$script:contrast = New-Object Collections.ArrayList
$script:pressable = New-Object Collections.ArrayList
$black = @(0, 0, 0)
Measure-Text $page $black @() 'shown'
foreach ($x in @($script:pressable)) {
    $c = $x.Node
    # the mouse cannot be put on a picture: what the hover triggers set is set by hand, then taken off again
    $done = @(foreach ($s in @(Get-HoverSetters $c)) {
            $target = $(if ($s.TargetName) { $c.Template.FindName($s.TargetName, $c) } else { $c })
            $target.SetValue($s.Property, $s.Value); @{ T = $target; P = $s.Property } })
    $page.UpdateLayout(); Measure-Text $c $x.Under $x.Fades 'hover'
    foreach ($d in $done) { $d.T.ClearValue($d.P) }
    $was = $c.IsEnabled; $c.IsEnabled = $false; $page.UpdateLayout(); Measure-Text $c $x.Under $x.Fades 'disabled'; $c.IsEnabled = $was
}
$tip = New-Object Windows.Controls.ToolTip
$style = $page.TryFindResource([Windows.Controls.ToolTip]); if ($style) { $tip.Style = $style }
$tip.Content = 'Relay does nothing until you press Start'
$tip.Measure($size); $tip.Arrange((New-Object Windows.Rect $tip.DesiredSize)); $tip.UpdateLayout()
Measure-Text $tip (Paint $black (Get-Brush '#06080e')) @() 'tooltip'
$out.contrast = @($script:contrast | Sort-Object { $_.ratio })
[IO.File]::WriteAllText($Shot + '.json', ($out | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
Wait-Jobs     # "Update&" leaves its job running for the picture
Remove-Item -LiteralPath $Temp -Recurse -Force -ErrorAction SilentlyContinue
exit 0
