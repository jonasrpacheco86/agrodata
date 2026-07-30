# Entradas do provisionamento. Nada aqui tem segredo: chaves de API e SSH ficam fora do
# repositório (ADR-001), referenciadas por caminho.

variable "tenancy_ocid" {
  description = "OCID da tenancy (Console → Perfil → Tenancy)"
  type        = string
}

variable "user_ocid" {
  description = "OCID do usuário dono da chave de API"
  type        = string
}

variable "fingerprint" {
  description = "Fingerprint da chave de API cadastrada no usuário"
  type        = string
}

variable "private_key_path" {
  description = "Caminho LOCAL da chave privada de API (fora do repositório)"
  type        = string
}

variable "region" {
  description = "Região da tenancy. Ampere A1 vive em falta de capacidade em algumas regiões — se o apply falhar com 'Out of host capacity', tente outra ou repita mais tarde."
  type        = string
}

variable "compartment_ocid" {
  description = "OCID do compartimento onde a VM será criada (pode ser a própria tenancy)"
  type        = string
}

variable "ssh_public_key" {
  description = "Conteúdo da chave pública SSH que poderá entrar na VM"
  type        = string
}

variable "ssh_cidr" {
  description = "Faixa autorizada a abrir SSH. NÃO use 0.0.0.0/0: a porta 22 aberta ao mundo é o item mais atacado de qualquer VM pública, e aqui não há motivo — só o operador entra."
  type        = string
}

variable "ocpus" {
  description = "OCPUs da VM. O Always Free dá 2 no total (Ampere A1)."
  type        = number
  default     = 1
}

variable "memoria_gb" {
  description = <<-EOT
    Memória da VM. 4 GB, e não os 12 do teto gratuito, por duas razões que apontam para o mesmo
    número: o workload medido cabe folgado (MCP com o modelo residente deu 743 MB, mais Postgres),
    e a Oracle pode recuperar instância Always Free ociosa por 7 dias quando CPU, rede E memória
    ficam abaixo de 20% ao mesmo tempo. Com 4 GB a barra de memória é 800 MB, que o serviço
    ultrapassa em operação normal; com 12 GB seriam 2,4 GB, que ele não alcançaria. Mitigação, não
    garantia — a Oracle não documenta como mede. Ver ADR-011.
  EOT
  type        = number
  default     = 4
}

variable "boot_volume_gb" {
  description = "Disco de boot. Mínimo 47 GB; o Always Free dá 200 GB no total."
  type        = number
  default     = 50
}

variable "nome" {
  description = "Prefixo dos recursos criados"
  type        = string
  default     = "agrodata"
}
