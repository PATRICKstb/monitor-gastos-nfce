<#
.SYNOPSIS
    Gera um pacote .zip limpo do projeto na pasta pai, preservando a pasta .git (histórico de commits)
    e excluindo ambientes virtuais, segredos (.env), caches, logs e bancos SQLite locais.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\gerar_zip_limpo.ps1
#>

param(
    [string]$NomeArquivo = "monitor-gastos-nfce-entrega.zip"
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$RaizProjeto = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PastaPai = Split-Path $RaizProjeto -Parent

if ([System.IO.Path]::IsPathRooted($NomeArquivo)) {
    $DestinoZip = $NomeArquivo
} else {
    $DestinoZip = Join-Path $PastaPai $NomeArquivo
}

if (Test-Path $DestinoZip) {
    Remove-Item $DestinoZip -Force
}

# Diretórios excluídos em qualquer profundidade (OBSERVAÇÃO: .git É PRESERVADO!)
$DiretoriosExcluidos = @(
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "htmlcov",
    ".vscode",
    ".idea"
)

# Arquivos exatos excluídos (segredos e lixo de SO)
$ArquivosExcluidos = @(
    ".env",
    ".env.local",
    "secrets.toml",
    "Thumbs.db",
    "desktop.ini",
    ".DS_Store"
)

# Extensões excluídas (bytecode, bancos locais, logs e outros zips)
$ExtensoesExcluidas = @(
    ".pyc",
    ".pyo",
    ".pyd",
    ".db",
    ".db-journal",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
    ".zip",
    ".log"
)

function DeveExcluirArquivo {
    param([string]$CaminhoRelativo, [System.IO.FileInfo]$Arquivo)

    $partes = $CaminhoRelativo -split "[\\/]"
    foreach ($parte in $partes) {
        if ($DiretoriosExcluidos -contains $parte) {
            return $true
        }
    }

    if ($ArquivosExcluidos -contains $Arquivo.Name) {
        return $true
    }

    if ($ExtensoesExcluidas -contains $Arquivo.Extension.ToLowerInvariant()) {
        return $true
    }

    return $false
}

$zip = [System.IO.Compression.ZipFile]::Open($DestinoZip, [System.IO.Compression.ZipArchiveMode]::Create)
$totalArquivos = 0

try {
    $todosArquivos = Get-ChildItem -Path $RaizProjeto -Recurse -File -Force
    foreach ($arq in $todosArquivos) {
        $relativo = $arq.FullName.Substring($RaizProjeto.Length).TrimStart("\", "/")
        if (DeveExcluirArquivo -CaminhoRelativo $relativo -Arquivo $arq) {
            continue
        }

        $entryName = $relativo -replace "\\", "/"
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip,
            $arq.FullName,
            $entryName,
            [System.IO.Compression.CompressionLevel]::Optimal
        ) | Out-Null
        $totalArquivos++
    }
}
finally {
    $zip.Dispose()
}

$tamanhoKB = [Math]::Round((Get-Item $DestinoZip).Length / 1KB, 1)
$tamanhoMB = [Math]::Round((Get-Item $DestinoZip).Length / 1MB, 2)
Write-Host "ZIP limpo gerado com sucesso: $DestinoZip" -ForegroundColor Green
Write-Host "Arquivos empacotados (incluindo historico .git): $totalArquivos | Tamanho: $tamanhoKB KB ($tamanhoMB MB)" -ForegroundColor Cyan
