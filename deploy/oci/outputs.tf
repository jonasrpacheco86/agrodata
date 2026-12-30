output "ip_publico" {
  description = "Aponte o A record de agrodata.agilit.me para este endereço."
  value       = oci_core_public_ip.ip.ip_address
}

output "ssh" {
  description = "Comando de acesso (a chave privada é a par da ssh_public_key informada)."
  value       = "ssh ubuntu@${oci_core_public_ip.ip.ip_address}"
}

output "tunel_postgres" {
  description = "Túnel para a ingestão local escrever no banco da VM sem expor a 5432."
  value       = "ssh -N -L 15432:localhost:5432 ubuntu@${oci_core_public_ip.ip.ip_address}"
}
