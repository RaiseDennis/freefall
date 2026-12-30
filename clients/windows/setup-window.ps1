<#
The setup window. "Install Freefall.cmd" opens it. It asks where the AI should run, then runs
install-windows.ps1 and choose-model.ps1 without a console and shows how far they are.
-Picture FILE draws each page to FILE-1.png ... and exits (for checking the design).
#>
param([string]$Picture)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
$Here = $PSScriptRoot
$Root = Split-Path (Split-Path $Here)
$InstallDir = "$env:LOCALAPPDATA\Freefall"
$Log = Join-Path ([IO.Path]::GetTempPath()) 'freefall-setup.log'

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Install Freefall" Width="640" Height="620" ResizeMode="CanMinimize" WindowStartupLocation="CenterScreen"
        Background="#0f1422" Foreground="#f3f5fa" FontFamily="Segoe UI" FontSize="14" UseLayoutRounding="True">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Foreground" Value="White"/><Setter Property="Background" Value="#ff5c2c"/>
      <Setter Property="FontWeight" Value="SemiBold"/><Setter Property="Padding" Value="26,10"/><Setter Property="Cursor" Value="Hand"/>
      <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="Button">
        <Border x:Name="b" Background="{TemplateBinding Background}" CornerRadius="8" Padding="{TemplateBinding Padding}">
          <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/></Border>
        <ControlTemplate.Triggers>
          <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="b" Property="Opacity" Value="0.88"/></Trigger>
          <Trigger Property="IsKeyboardFocused" Value="True"><Setter TargetName="b" Property="BorderBrush" Value="White"/><Setter TargetName="b" Property="BorderThickness" Value="1"/></Trigger>
          <Trigger Property="IsEnabled" Value="False"><Setter TargetName="b" Property="Opacity" Value="0.4"/></Trigger>
        </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
    </Style>
    <Style x:Key="Card" TargetType="RadioButton">
      <Setter Property="Foreground" Value="#f3f5fa"/><Setter Property="Cursor" Value="Hand"/>
      <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="RadioButton">
        <Border x:Name="b" Background="#182033" BorderBrush="#33405f" BorderThickness="2" CornerRadius="12" Padding="18,16"><ContentPresenter/></Border>
        <ControlTemplate.Triggers>
          <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="b" Property="Background" Value="#222c44"/></Trigger>
          <Trigger Property="IsKeyboardFocused" Value="True"><Setter TargetName="b" Property="BorderBrush" Value="White"/></Trigger>
          <Trigger Property="IsChecked" Value="True"><Setter TargetName="b" Property="BorderBrush" Value="#ff5c2c"/></Trigger>
        </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
    </Style>
    <Style x:Key="Soft" TargetType="TextBlock"><Setter Property="Foreground" Value="#9aa5bd"/><Setter Property="TextWrapping" Value="Wrap"/></Style>
  </Window.Resources>
  <Grid Margin="34,26">
    <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="*"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
    <StackPanel Orientation="Horizontal">
      <Image x:Name="Logo" Width="52" Height="52" Margin="0,0,14,0"/>
      <StackPanel VerticalAlignment="Center">
        <TextBlock x:Name="Heading" Text="Install Freefall" FontSize="24" FontWeight="SemiBold"/>
        <TextBlock x:Name="Sub" Style="{StaticResource Soft}" Text="Tell your PC what to do, and it does it."/>
      </StackPanel>
    </StackPanel>
    <StackPanel x:Name="Choose" Grid.Row="1" Margin="0,24,0,0">
      <TextBlock Text="Where should the AI run?" FontSize="17" FontWeight="SemiBold" Margin="0,0,0,12"/>
      <Grid>
        <Grid.ColumnDefinitions><ColumnDefinition/><ColumnDefinition Width="14"/><ColumnDefinition/></Grid.ColumnDefinitions>
        <RadioButton x:Name="OnPc" Style="{StaticResource Card}" IsChecked="True"><StackPanel>
          <TextBlock Text="On this PC" FontSize="17" FontWeight="SemiBold"/>
          <TextBlock Style="{StaticResource Soft}" Margin="0,6,0,0" Text="Free and private. Your screen never leaves this PC. No account needed."/></StackPanel></RadioButton>
        <RadioButton x:Name="InCloud" Grid.Column="2" Style="{StaticResource Card}"><StackPanel>
          <TextBlock Text="In the cloud" FontSize="17" FontWeight="SemiBold"/>
          <TextBlock Style="{StaticResource Soft}" Margin="0,6,0,0" Text="Stronger, for any PC. Needs a paid key from OpenAI, Anthropic or OpenRouter."/></StackPanel></RadioButton>
      </Grid>
      <StackPanel x:Name="PcPart" Margin="0,20,0,0">
        <TextBlock Text="Model" Margin="0,0,0,6"/>
        <ComboBox x:Name="Models" Padding="10,8" Foreground="#111"/>
        <TextBlock x:Name="PcNote" Style="{StaticResource Soft}" Margin="0,8,0,0"/>
      </StackPanel>
      <StackPanel x:Name="CloudPart" Margin="0,20,0,0" Visibility="Collapsed">
        <Grid><Grid.ColumnDefinitions><ColumnDefinition Width="170"/><ColumnDefinition/></Grid.ColumnDefinitions>
          <StackPanel><TextBlock Text="Company" Margin="0,0,0,6"/>
            <ComboBox x:Name="Company" Padding="10,8" Foreground="#111" SelectedIndex="0"><ComboBoxItem>OpenAI</ComboBoxItem><ComboBoxItem>Anthropic</ComboBoxItem><ComboBoxItem>OpenRouter</ComboBoxItem></ComboBox></StackPanel>
          <StackPanel Grid.Column="1" Margin="14,0,0,0"><TextBlock Margin="0,0,0,6">Your key  (<Hyperlink x:Name="GetKey" Foreground="#ff7a52">get one</Hyperlink>)</TextBlock>
            <PasswordBox x:Name="Key" Padding="8" Background="#222c44" Foreground="White" BorderBrush="#33405f" CaretBrush="White"/></StackPanel></Grid>
        <TextBlock Style="{StaticResource Soft}" Margin="0,8,0,0" Text="The company receives pictures of your screen while Freefall works, and charges your account. Leave the key empty to use one you saved before."/>
      </StackPanel>
      <CheckBox x:Name="Voice" IsChecked="True" Foreground="#f3f5fa" Margin="0,18,0,0" Content="Voice control (670 MB download; your voice stays on this PC)"/>
    </StackPanel>
    <StackPanel x:Name="Work" Grid.Row="1" Margin="0,24,0,0" Visibility="Collapsed">
      <StackPanel x:Name="Steps"/>
      <ProgressBar x:Name="Bar" Height="8" Margin="0,16,0,8" Background="#222c44" Foreground="#ff5c2c" BorderThickness="0" IsIndeterminate="True"/>
      <TextBlock x:Name="Now" Style="{StaticResource Soft}" MaxHeight="110"/>
    </StackPanel>
    <DockPanel Grid.Row="2" LastChildFill="False">
      <TextBlock x:Name="Foot" Style="{StaticResource Soft}" FontSize="12" VerticalAlignment="Center" MaxWidth="340" Text="If Windows asks whether an installer may make changes, choose Yes."/>
      <Button x:Name="Go" DockPanel.Dock="Right" Content="Install" IsDefault="True"/>
    </DockPanel>
  </Grid>
</Window>
'@
$window = [Windows.Markup.XamlReader]::Load((New-Object Xml.XmlNodeReader $xaml))
$ui = @{}
$xaml.SelectNodes('//*[@*[local-name()="Name"]]') | ForEach-Object {
    $name = $_.GetAttribute('Name', 'http://schemas.microsoft.com/winfx/2006/xaml')
    if ($name -and $name -ne 'b') { $ui[$name] = $window.FindName($name) }
}
$icon = [Windows.Media.Imaging.BitmapDecoder]::Create([Uri](Join-Path $Here 'freefall.ico'), 'None', 'OnLoad')
$window.Icon = $icon.Frames | Sort-Object PixelWidth | Select-Object -Last 1
$ui.Logo.Source = $window.Icon

$found = & (Join-Path $Here 'choose-model.ps1') -List | ConvertFrom-Json
foreach ($m in $found.Models) {
    $mark = if ($m.Best) { '   -   recommended for this PC' } else { '' }
    [void]$ui.Models.Items.Add("$($m.Name)   ($($m.Disk) GB download)$mark")
}
$best = [array]::IndexOf([object[]]@($found.Models | ForEach-Object { $_.Best }), $true)
$ui.Models.SelectedIndex = if ($best -ge 0) { $best } else { $found.Models.Count - 1 }
if ($best -lt 0) {
    $ui.PcNote.Text = "Your graphics card has $($found.Memory) GB of memory. That is too little for a quick local AI: the cloud is the better choice."
    $ui.InCloud.IsChecked = $true
} else { $ui.PcNote.Text = "Your graphics card has $($found.Memory) GB of memory. You can switch at any time in Freefall's settings." }

$state = @{ Page = 'choose'; Child = $null; Queue = @(); Read = 0; Steps = @(); Failed = $false }
$companies = @(@('openai', 'https://platform.openai.com/api-keys'), @('anthropic', 'https://platform.claude.com/settings/keys'), @('openrouter', 'https://openrouter.ai/keys'))

function Show-Part {
    $cloud = [bool]$ui.InCloud.IsChecked
    $ui.CloudPart.Visibility = if ($cloud) { 'Visible' } else { 'Collapsed' }
    $ui.PcPart.Visibility = if ($cloud) { 'Collapsed' } else { 'Visible' }
}
function Add-Step([string]$Text) {
    if ($state.Steps.Count) { $state.Steps[-1].Text = $state.Steps[-1].Text -replace '^\S+', [string][char]0x2713; $state.Steps[-1].Foreground = '#5fd08a' }
    $line = New-Object Windows.Controls.TextBlock
    $line.Text = "$([char]0x2022)  $Text"; $line.Margin = '0,4'; $line.TextWrapping = 'Wrap'
    $state.Steps += $line
    [void]$ui.Steps.Children.Add($line)
    $ui.Bar.IsIndeterminate = $true
    $ui.Now.Text = ''
}
function Start-Next {
    # One script after the other, each writing to the log this window reads.
    $next, $rest = $state.Queue
    $state.Queue = @($rest | Where-Object { $_ })
    $state.Read = 0
    $command = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; & $next *>&1 | ForEach-Object { ""`$_"" } | Out-File -Encoding utf8 -FilePath '$Log'; exit `$LASTEXITCODE"
    Remove-Item $Log -ErrorAction SilentlyContinue
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $state.Child = Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded" -WindowStyle Hidden -PassThru
    [void]$state.Child.Handle  # or ExitCode stays empty
}
function Quote([string]$Text) { "'" + $Text.Replace("'", "''") + "'" }
function Start-Install {
    $install = "powershell -NoProfile -ExecutionPolicy Bypass -File $(Quote "$Root\install-windows.ps1") -NoKey"
    if (-not $ui.Voice.IsChecked) { $install += ' -NoVoice' }
    $choose = "powershell -NoProfile -ExecutionPolicy Bypass -File $(Quote "$Here\choose-model.ps1") -FromFreefall"
    if ($ui.InCloud.IsChecked) {
        $env:FREEFALL_SETUP_KEY = $ui.Key.Password  # for the child only: never on a command line or in the log
        $choose += " -Cloud $($companies[$ui.Company.SelectedIndex][0])"
    } else { $choose += " -Local -Model $(Quote $found.Models[$ui.Models.SelectedIndex].Name)" }
    # The choice first: a wrong key shows at once, not after the long part.
    $state.Queue = if ($ui.InCloud.IsChecked) { @($choose, $install) } else { @($install, $choose) }
    $state.Failed = $false; $state.Steps = @(); $ui.Steps.Children.Clear()
    $state.Page = 'work'
    $ui.Choose.Visibility = 'Collapsed'; $ui.Work.Visibility = 'Visible'; $ui.Bar.Visibility = 'Visible'
    $ui.Heading.Text = 'Installing Freefall'; $ui.Sub.Text = 'This can take a while the first time. You can minimise this window.'
    $ui.Now.Foreground = '#9aa5bd'
    $ui.Go.Visibility = 'Hidden'
    Start-Next
}
function Read-Log {
    if (-not (Test-Path $Log)) { return }
    $stream = [IO.File]::Open($Log, 'Open', 'Read', 'ReadWrite')
    try { $lines = @((New-Object IO.StreamReader($stream)).ReadToEnd() -split "`r?`n") } finally { $stream.Dispose() }
    for (; $state.Read -lt $lines.Count - 1; $state.Read++) {
        $line = $lines[$state.Read].Trim()
        if (-not $line) { continue }
        if ($line -match '^==> (.+)') { Add-Step $Matches[1] }
        elseif ($line -match '^(\d+)% ') { $ui.Bar.IsIndeterminate = $false; $ui.Bar.Value = [int]$Matches[1]; $ui.Now.Text = $line }
        elseif ($line -notmatch '^(\||=|-->|\d+ \||\+|At |warning:|note:|help:)|CategoryInfo|FullyQualifiedErrorId') { $ui.Now.Text = $line }
    }
}
function Show-End([bool]$Ok) {
    $env:FREEFALL_SETUP_KEY = $null
    $ui.Go.Visibility = 'Visible'
    $ui.Bar.Visibility = 'Collapsed'
    $state.Page = if ($Ok) { 'done' } else { 'failed' }
    if ($Ok) {
        $ui.Key.Clear()
        $state.Steps[-1].Text = $state.Steps[-1].Text -replace '^\S+', [string][char]0x2713; $state.Steps[-1].Foreground = '#5fd08a'
        $ui.Heading.Text = 'Freefall is ready'; $ui.Sub.Text = 'Hold F9 and say what you want. Esc twice stops it.'
        $ui.Now.Text = 'Freefall is on your desktop and in the Start menu. Closing its window stops it; minimised, it keeps listening for F9.'
        $ui.Foot.Text = ''; $ui.Go.Content = 'Start Freefall'
    } else {
        if ($state.Steps.Count) { $state.Steps[-1].Foreground = '#ff8a8a' }
        $why = @(Get-Content $Log -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_.Trim() -and $_ -notmatch '^(Nothing was changed|==> )' } | Select-Object -Last 2)
        $ui.Heading.Text = 'That did not work'; $ui.Sub.Text = 'Nothing is broken. Fix this and try again.'
        $ui.Now.Text = $why -join "`n"; $ui.Now.Foreground = '#ff8a8a'
        $ui.Foot.Text = "Everything it said: $Log"; $ui.Go.Content = 'Back'
    }
}

$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(200)
$timer.Add_Tick({
    if ($state.Page -ne 'work' -or -not $state.Child) { return }
    $ended = $state.Child.HasExited
    Read-Log
    if (-not $ended) { return }
    if ($state.Child.ExitCode -ne 0) { Show-End $false }
    elseif ($state.Queue.Count) { Start-Next }
    else { Show-End $true }
})
$ui.OnPc.Add_Checked({ Show-Part })
$ui.InCloud.Add_Checked({ Show-Part })
$ui.GetKey.Add_Click({ Start-Process $companies[$ui.Company.SelectedIndex][1] })
$ui.Go.Add_Click({
    switch ($state.Page) {
        'choose' { Start-Install }
        'failed' {
            $state.Page = 'choose'
            $ui.Work.Visibility = 'Collapsed'; $ui.Choose.Visibility = 'Visible'
            $ui.Heading.Text = 'Install Freefall'; $ui.Sub.Text = 'Tell your PC what to do, and it does it.'
            $ui.Foot.Text = 'If Windows asks whether an installer may make changes, choose Yes.'; $ui.Go.Content = 'Install'
        }
        'done' {
            # Through Explorer: without administrator rights, and with a key saved above.
            explorer.exe (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Freefall.lnk')
            $window.Close()
        }
    }
})
$window.Add_Closing({
    if ($state.Page -ne 'work') { return }
    $answer = [Windows.MessageBox]::Show($window, 'Freefall is still being installed. Stop now? You can start again later.', 'Install Freefall', 'YesNo', 'Warning', 'No')
    if ($answer -ne 'Yes') { $_.Cancel = $true; return }
    if (-not $state.Child.HasExited) { & taskkill.exe /PID $state.Child.Id /T /F | Out-Null }
})
Show-Part
if ($Picture) {
    function Save-Picture([int]$Number) {
        $window.UpdateLayout()
        $image = New-Object Windows.Media.Imaging.RenderTargetBitmap ([int]$window.ActualWidth), ([int]$window.ActualHeight), 96, 96, ([Windows.Media.PixelFormats]::Pbgra32)
        $image.Render($window)
        $png = New-Object Windows.Media.Imaging.PngBitmapEncoder
        $png.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($image))
        $file = [IO.File]::Create("$Picture-$Number.png")
        try { $png.Save($file) } finally { $file.Dispose() }
    }
    $window.ShowActivated = $false
    $window.Show()
    Save-Picture 1
    $ui.InCloud.IsChecked = $true; Save-Picture 2
    $ui.Choose.Visibility = 'Collapsed'; $ui.Work.Visibility = 'Visible'
    Add-Step 'Building the Windows client'; Add-Step 'Downloading qwen3.5:27b'
    $ui.Bar.IsIndeterminate = $false; $ui.Bar.Value = 45; $ui.Now.Text = '45% of 15 GB'; Save-Picture 3
    Show-End $true; Save-Picture 4
    $window.Close()
    exit 0
}
$timer.Start()
[void]$window.ShowDialog()
