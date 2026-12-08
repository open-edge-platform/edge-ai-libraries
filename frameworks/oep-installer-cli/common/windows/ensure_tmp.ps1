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
        [string]$Prefix,
        [switch]$AllowAdministrators
    )

    $basePath = EnsureTmpInit
    $leafName = 'openedge-cli'
    if (-not [string]::IsNullOrEmpty($Prefix)) {
        $leafName = '{0}-{1}' -f $leafName, $Prefix
    }
    $targetPath = Join-Path $basePath ('{0}-{1}' -f $leafName, [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $targetPath -Force)
    EnsureTmpSetAccess -Path $targetPath -Directory -AllowAdministrators:$AllowAdministrators
    return $targetPath
}

function EnsureTmpfile {
    param(
        [string]$Prefix,
        [string]$Suffix,
        [switch]$AllowAdministrators
    )

    $basePath = EnsureTmpInit
    $leafName = 'openedge-cli-{0}' -f $Prefix
    $targetPath = Join-Path $basePath ('{0}.{1}{2}' -f $leafName, [guid]::NewGuid().ToString('N'), $Suffix)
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

function EnsureTmpInit {
    if ($null -eq (Get-Variable -Name EnsureTmpRootPath -Scope Script -ErrorAction SilentlyContinue)) {
        $script:EnsureTmpRootPath = $null
    }
    if (-not [string]::IsNullOrEmpty($script:EnsureTmpRootPath) -and (Test-Path -LiteralPath $script:EnsureTmpRootPath)) {
        return $script:EnsureTmpRootPath
    }

    $tmpParent = Join-Path (EnsureProjectPath) 'tmp'
    [void](New-Item -ItemType Directory -Path $tmpParent -Force -ErrorAction Stop)
    $targetPath = Join-Path $tmpParent ('run.{0}' -f [guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $targetPath -ErrorAction Stop)
    try {
        EnsureTmpSetAccess -Path $targetPath -Directory
        EnsureTrap -CleanupPath $targetPath | Out-Null
        $script:EnsureTmpRootPath = $targetPath
        return $targetPath
    }
    catch {
        Remove-Item -LiteralPath $targetPath -Force -Recurse -ErrorAction SilentlyContinue
        throw
    }
}
