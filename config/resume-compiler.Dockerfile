FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends texlive-latex-extra lmodern cm-super \
    && cd /tmp \
    && apt-get download texlive-fonts-extra \
    && dpkg-deb --fsys-tarfile texlive-fonts-extra_*.deb \
        | tar -x -C / --wildcards './usr/share/texlive/texmf-dist/*/sourcesanspro/*' \
            './usr/share/texlive/texmf-dist/tex/latex/mweights/*' './usr/share/texlive/texmf-dist/tex/latex/ly1/*' \
            './usr/share/doc/texlive-fonts-extra/copyright' \
    && rm texlive-fonts-extra_*.deb \
    && mktexlsr \
    && updmap-sys --enable Map=SourceSansPro.map \
    && rm -rf /var/lib/apt/lists/*
ENV openin_any=p openout_any=p shell_escape=f HOME=/work
COPY <<'SCRIPT' /usr/local/bin/friday-compile
set -eu
grep -Eq '^Seccomp:[[:space:]]+2$' /proc/self/status
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
ulimit -t 12
ulimit -f 8192
umask 077
cat > resume.tex
timeout -k 1s 18s pdflatex -no-shell-escape -halt-on-error -interaction=nonstopmode \
    -file-line-error resume.tex > engine.log 2>&1 || {
    code=$?
    case "$code" in 124|137) exit 45 ;; esac
    if grep -Eq 'LaTeX Error: File .* not found' engine.log; then exit 42; fi
    exit 43
}
# A pinned decorative frame can contribute one interword space to its own paragraph.
# All editable overflow, vertical overflow, and larger warnings remain errors.
if ! awk -v frames="$*" '
    BEGIN { count = split(frames, allowed, " ") }
    /Overfull .[hv]box/ {
        if ($2 != "\\hbox" || $3 !~ /^\([0-9]+([.][0-9]+)?pt$/ ||
            $4 != "too" || $5 != "wide)" || $(NF-1) != "lines") { failed = 1; next }
        width = $3
        sub(/^\(/, "", width)
        sub(/pt$/, "", width)
        match_line = 0
        for (i = 1; i <= count; i++) if ($NF == allowed[i]) match_line = 1
        if (!match_line || width + 0 > 4) failed = 1
    }
    END { exit failed ? 1 : 0 }
' engine.log; then exit 44; fi
test -s resume.pdf
cat resume.pdf
SCRIPT
WORKDIR /work
USER 65534:65534
ENTRYPOINT ["/bin/sh", "/usr/local/bin/friday-compile"]
