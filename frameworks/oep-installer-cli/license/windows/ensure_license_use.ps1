function EnsureLicenseUseModel {
    param(
        [string]$Name,
        [string]$Url
    )

    $id = $Name -creplace '[^A-Za-z0-9._-]', ''
    @"
@@LICENSE-ID $id
@@LICENSE-TITLE $Name Model License

The $Name model is used in the sample application. The model is subject to its license as follows:

  $Url

Disclaimer: by downloading and using this model, you confirm that you accept the license terms and agree to comply with any applicable model-use and privacy requirements.
"@
}