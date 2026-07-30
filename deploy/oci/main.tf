# AgroData — VM Always Free da OCI que hospeda o demo público (ADR-011).
#
#   terraform init && terraform apply
#
# O que este arquivo cria é só a infraestrutura: rede, regras de borda, VM com Docker instalado e
# um IP que sobrevive à recriação da instância. O que roda em cima dela (compose, segredos, dados)
# é passo de runbook — ver ../README.md. A separação é proposital: segredo não entra em estado do
# Terraform, que é um arquivo que ninguém trata como segredo.

terraform {
  required_version = ">= 1.5"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 6.0"
    }
  }
}

provider "oci" {
  tenancy_ocid     = var.tenancy_ocid
  user_ocid        = var.user_ocid
  fingerprint      = var.fingerprint
  private_key_path = var.private_key_path
  region           = var.region
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

# Imagem oficial Ubuntu 24.04 para aarch64. Filtrar por shape evita o erro clássico de subir uma
# imagem x86 numa VM Ampere.
data "oci_core_images" "ubuntu_arm" {
  compartment_id           = var.compartment_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "24.04"
  shape                    = "VM.Standard.A1.Flex"
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

# --- Rede -------------------------------------------------------------------------------------

resource "oci_core_vcn" "vcn" {
  compartment_id = var.compartment_ocid
  cidr_blocks    = ["10.0.0.0/16"]
  display_name   = "${var.nome}-vcn"
  dns_label      = "agrodata"
}

resource "oci_core_internet_gateway" "igw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.vcn.id
  display_name   = "${var.nome}-igw"
}

resource "oci_core_route_table" "rt" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.vcn.id
  display_name   = "${var.nome}-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_internet_gateway.igw.id
  }
}

# A superfície pública inteira do projeto está nestas três regras (ADR-008): HTTP para o desafio
# ACME e o redirecionamento, HTTPS para o serviço, SSH só para o operador. Postgres (5432) não
# aparece — a ingestão entra por túnel sobre o SSH que já está aqui.
resource "oci_core_security_list" "sl" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.vcn.id
  display_name   = "${var.nome}-sl"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
  }

  ingress_security_rules {
    protocol = "6" # TCP
    source   = "0.0.0.0/0"
    tcp_options {
      min = 80
      max = 80
    }
  }

  ingress_security_rules {
    protocol = "6"
    source   = "0.0.0.0/0"
    tcp_options {
      min = 443
      max = 443
    }
  }

  ingress_security_rules {
    protocol = "6"
    source   = var.ssh_cidr
    tcp_options {
      min = 22
      max = 22
    }
  }
}

resource "oci_core_subnet" "subnet" {
  compartment_id    = var.compartment_ocid
  vcn_id            = oci_core_vcn.vcn.id
  cidr_block        = "10.0.1.0/24"
  display_name      = "${var.nome}-subnet"
  dns_label         = "publica"
  route_table_id    = oci_core_route_table.rt.id
  security_list_ids = [oci_core_security_list.sl.id]
}

# --- Instância --------------------------------------------------------------------------------

resource "oci_core_instance" "vm" {
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[0].name
  compartment_id      = var.compartment_ocid
  display_name        = "${var.nome}-mcp"
  shape               = "VM.Standard.A1.Flex"

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memoria_gb
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu_arm.images[0].id
    boot_volume_size_in_gbs = var.boot_volume_gb
  }

  create_vnic_details {
    subnet_id = oci_core_subnet.subnet.id
    # false de propósito: o IP público vem do recurso reservado abaixo. Um IP efêmero morreria
    # junto com a instância e levaria o registro DNS junto.
    assign_public_ip = false
  }

  metadata = {
    ssh_authorized_keys = var.ssh_public_key
    user_data           = base64encode(file("${path.module}/cloud-init.yaml"))
  }
}

# --- IP público reservado ----------------------------------------------------------------------
# Reservado, e não efêmero, porque o `agrodata.agilit.me` aponta para ele por A record: se a
# instância for recriada (por recuperação de ociosidade, por upgrade, por engano), o IP continua
# nosso e o DNS não precisa ser tocado. É o que faz "recriar com terraform apply" ser de fato uma
# mitigação, e não meia mitigação.
#
# Ressalva honesta: relatos da comunidade dizem que tenancy gratuita tem direito a um IP
# reservado, mas a página oficial de Always Free não o enumera. Confirme no console; se for
# cobrado (~US$ 3/mês) e não valer a pena, troque por `assign_public_ip = true` acima, remova este
# bloco e aceite reapontar o DNS a cada recriação.

data "oci_core_vnic_attachments" "vnics" {
  compartment_id = var.compartment_ocid
  instance_id    = oci_core_instance.vm.id
}

data "oci_core_private_ips" "privados" {
  vnic_id = data.oci_core_vnic_attachments.vnics.vnic_attachments[0].vnic_id
}

resource "oci_core_public_ip" "ip" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.nome}-ip"
  lifetime       = "RESERVED"
  private_ip_id  = data.oci_core_private_ips.privados.private_ips[0].id
}
