# Force `set_aside_bad_frames_enabled = "false"` in a TOML config read on stdin or as a file.
#
# Used by realrun.sh so that a run on a copy library can never move the real frame files the
# copy still lists into an `_excluded` folder. The key is replaced inside [Processing.Siril], or
# added at the end of that section; the section is added when the config has none.
/^\[/ {
  if (in_siril && !done) { print "set_aside_bad_frames_enabled = \"false\""; done = 1 }
  in_siril = ($0 ~ /^\["?Processing\.Siril"?\]/)
  seen = seen || in_siril
}
in_siril && /^set_aside_bad_frames_enabled[ \t]*=/ {
  if (!done) print "set_aside_bad_frames_enabled = \"false\""
  done = 1
  next
}
{ print }
END {
  if (!done) {
    if (!seen) print "[\"Processing.Siril\"]"
    print "set_aside_bad_frames_enabled = \"false\""
  }
}
