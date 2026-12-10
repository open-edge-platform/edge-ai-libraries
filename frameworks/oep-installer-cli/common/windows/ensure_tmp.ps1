Set-StrictMode -Version 2.0

function EnsureTmpSetAccess {
    param(
        [string]$Path,
        [switch]$Directory,
        [switch]$AllowAdministrators
    )

    $acl = Get-Acl -Path $Path
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @($acl.Access)) {
        [void]$acl.RemoveAccessRule($rule)
    }
    $currentIdentity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $currentUserSid = $currentIdentity.User
    $acl.SetOwner($currentUserSid)
    $systemSid = New-Object Security.Principal.SecurityIdentifier([Security.Principal.WellKnownSidType]::LocalSystemSid, $null)
    $inheritance = if ($Directory) { 'ContainerInherit,ObjectInherit' } else { 'None' }
    $userRule = New-Object Security.AccessControl.FileSystemAccessRule($currentUserSid, 'FullControl', $inheritance, 'None', 'Allow')
    $systemRule = New-Object Security.AccessControl.FileSystemAccessRule($systemSid, 'FullControl', $inheritance, 'None', 'Allow')
    $acl.AddAccessRule($userRule)
    $acl.AddAccessRule($systemRule)
    if ($AllowAdministrators) {
        $administratorsSid = New-Object Security.Principal.SecurityIdentifier([Security.Principal.WellKnownSidType]::BuiltinAdministratorsSid, $null)
        $administratorsRule = New-Object Security.AccessControl.FileSystemAccessRule($administratorsSid, 'FullControl', $inheritance, 'None', 'Allow')
        $acl.AddAccessRule($administratorsRule)
    }
    Set-Acl -Path $Path -AclObject $acl
}

function EnsureTmpdir {
    param(
        [Parameter(Position = 0)]
        [string]$Prefix,
        [Parameter(Position = 1)]
        [switch]$AllowAdministrators,
        [Parameter(Position = 2)]
        [string]$ParentPath
    )

    if ([string]::IsNullOrWhiteSpace($ParentPath)) {
        $ParentPath = Join-Path (EnsureProjectPath) 'tmp'
    }
    [void](New-Item -ItemType Directory -Path $ParentPath -Force -ErrorAction Stop)
    $leafName = 'openedge-cli'
    if (-not [string]::IsNullOrEmpty($Prefix)) {
        $leafName = '{0}-{1}' -f $leafName, $Prefix
    }
    $targetPath = Join-Path $ParentPath ('{0}-{1}' -f $leafName, [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $targetPath -Force)
    EnsureTmpSetAccess -Path $targetPath -Directory -AllowAdministrators:$AllowAdministrators
    return $targetPath
}

function EnsureTmpfile {
    param(
        [Parameter(Position = 0)]
        [string]$Prefix,
        [Parameter(Position = 1)]
        [string]$Suffix,
        [Parameter(Position = 2)]
        [switch]$AllowAdministrators,
        [Parameter(Position = 3)]
        [string]$ParentPath
    )

    if ([string]::IsNullOrWhiteSpace($ParentPath)) {
        $ParentPath = Join-Path (EnsureProjectPath) 'tmp'
    }
    [void](New-Item -ItemType Directory -Path $ParentPath -Force -ErrorAction Stop)
    $leafName = 'openedge-cli-{0}' -f $Prefix
    $targetPath = Join-Path $ParentPath ('{0}.{1}{2}' -f $leafName, [guid]::NewGuid().ToString('N'), $Suffix)
    [void](New-Item -ItemType File -Path $targetPath)
    try {
        EnsureTmpSetAccess -Path $targetPath -AllowAdministrators:$AllowAdministrators
        return $targetPath
    }
    catch {
        Remove-Item -LiteralPath $targetPath -Force -ErrorAction SilentlyContinue
        throw
    }
}
