# Sourced by connect.sh and warehouse.sh, which both have stop().
# SCRAM-SHA-256, the form in which PostgreSQL itself stores a password.
scramble() {
  PLAIN="$1" perl -MDigest::SHA=hmac_sha256,sha256 -MMIME::Base64 -e '
    my $plain = $ENV{PLAIN};
    die if $plain =~ /[^\x21-\x7e]/;
    open(my $random, "<:raw", "/dev/urandom") or die; read($random, my $salt, 16) == 16 or die;
    my $block = my $sum = hmac_sha256($salt . pack("N", 1), $plain);
    for (2 .. 4096) { $block = hmac_sha256($block, $plain); $sum ^= $block; }
    print "SCRAM-SHA-256\$4096:", encode_base64($salt, ""), "\$",
      encode_base64(sha256(hmac_sha256("Client Key", $sum)), ""), ":",
      encode_base64(hmac_sha256("Server Key", $sum), "");' 2>/dev/null ||
    stop "a password in .env has a space or a special letter; use letters, digits and signs"
}
