# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The books repository's shared paperback cover, as a starting point.

A manual's ``cover.latex`` fills the same ``@@field@@`` slots as this one
(the books repository's ``tools/book/cover.latex``, which its build fills
in), with a look of its own drawn from the manual's motif.  The docs ticket
that draws the cover is shown this, so that its agent keeps to the
contract and changes only the look.
"""

COVER_LATEX = r"""% SPDX-License-Identifier: GPL-3.0-or-later
% SPDX-FileCopyrightText: 2026 Martin J. Gallagher
%
% The paperback's cover, for any book here: back, spine and front in one
% piece, with 0.125 in of bleed round it. tools/book/build.mjs fills in every
% @@...@@: the sizes from the book's book.json and the page count, the words
% from book.json's "cover" and "blurb", and two pictures the book's own build
% makes (its cover art for the front, and a detail for the back).
%
% Drawn as a blueprint marked up in yellow, on a drafting grid -- 5 mm
% squares, a heavier line every 25 mm -- with the frame, zones and title
% block of a drawing sheet round each side. Taken from the
% datacenter-layout-viewer book's cover (books 1.0.0) without its colour key.
% Nothing on it is transparent: a printer wants nothing to flatten.
\documentclass{article}
\usepackage[paperwidth=@@cover-width@@in, paperheight=@@cover-height@@in, margin=0pt]{geometry}
\usepackage{fontspec}
\usepackage{xcolor}
\usepackage{graphicx}
\usepackage{tikz}
\usepackage{eso-pic}
\pagestyle{empty}
% Words on a cover are not broken, and a sentence ends with one space.
\frenchspacing
\hyphenpenalty=10000
\exhyphenpenalty=10000

% ---------------------------------------------------------------- type
% Inter from the folder LuaTeX runs in, where tools/upem.py has made its em
% 1000 units, so that its size is written as it is (a print file review
% reads Inter's own 2048-unit em as text under 5 pt). Nothing is under 6 pt.
\setmainfont{Inter}[Path=./,
  UprightFont=Inter-Regular.otf, BoldFont=Inter-SemiBold.otf,
  ItalicFont=Inter-Italic.otf, BoldItalicFont=Inter-SemiBoldItalic.otf]
\newfontfamily\coverdisplay{InterDisplay-Bold.otf}[Path=./]
\newfontfamily\coverlight{InterDisplay-Light.otf}[Path=./]
\newfontfamily\coverlabel{Inter-SemiBold.otf}[Path=./, LetterSpace=14]
\newfontfamily\coverzone{Inter-Medium.otf}[Path=./]
\newfontfamily\covermono{JetBrains Mono}[Scale=0.9, RawFeature={-calt;-liga}]
\newcommand\covercode[1]{{\covermono\color{covermark}#1}}

% ---------------------------------------------------------------- colour
% The dark look's: the sheet, its ink, the rule a title block is drawn in,
% and the yellow it is marked up in. The grid's two lines are the viewer's
% (rgba over the sheet), mixed here into solid colours a shade stronger,
% so that they print.
\definecolor{coverpaper}{HTML}{0F2238}
\definecolor{coverink}{HTML}{E6EDF5}
\definecolor{coverdim}{HTML}{A8BACD}
\definecolor{coverrule}{HTML}{C9D7E6}
\definecolor{covermark}{HTML}{FFC94D}
\definecolor{covergridminor}{HTML}{1C3046}
\definecolor{covergridmajor}{HTML}{2A425C}

% ---------------------------------------------------------------- sizes, in inches
\def\coverW{ @@cover-width@@ }
\def\coverH{ @@cover-height@@ }
\def\trimW{ @@trim-width@@ }
\def\trimH{ @@trim-height@@ }
\def\bleed{ @@bleed@@ }
\def\spine{ @@spine@@ }
\pgfmathsetmacro\backX{\bleed}
\pgfmathsetmacro\spineX{\bleed + \trimW}
\pgfmathsetmacro\frontX{\bleed + \trimW + \spine}
\pgfmathsetmacro\botY{\bleed}
\pgfmathsetmacro\topY{\bleed + \trimH}
% The sheet's frame: a fine line, then a band of zones, then a heavier line,
% the zones' letters inside the 0.5 in safety margin, clear of the trim.
\def\frameOut{0.45}
\def\frameIn{0.62}
\def\inset{0.95}

% One side's sheet: its frame and its zones, numbered across and lettered down.
% #1 the side's left edge (at the trim), #2 the number of zones across.
\newcommand\sheetframe[2]{%
  \pgfmathsetmacro\fx{#1}%
  \draw[coverrule, line width=0.45pt] (\fx+\frameOut, \botY+\frameOut) rectangle (\fx+\trimW-\frameOut, \topY-\frameOut);
  \draw[coverrule, line width=1.1pt] (\fx+\frameIn, \botY+\frameIn) rectangle (\fx+\trimW-\frameIn, \topY-\frameIn);
  \pgfmathsetmacro\zw{(\trimW-2*\frameOut)/#2}%
  \pgfmathsetmacro\zb{(\frameIn+\frameOut)/2}%
  \foreach \i in {1,...,#2} {
    \pgfmathsetmacro\zx{\fx+\frameOut+(\i-0.5)*\zw}
    \node[coverrule, font=\coverzone\fontsize{6}{7}\selectfont] at (\zx, \topY-\zb) {\i};
    \node[coverrule, font=\coverzone\fontsize{6}{7}\selectfont] at (\zx, \botY+\zb) {\i};
  }
  \pgfmathtruncatemacro\zn{#2-1}%
  \foreach \i in {1,...,\zn} {
    \pgfmathsetmacro\zx{\fx+\frameOut+\i*\zw}
    \draw[coverrule, line width=0.45pt] (\zx, \topY-\frameOut) -- (\zx, \topY-\frameIn);
    \draw[coverrule, line width=0.45pt] (\zx, \botY+\frameOut) -- (\zx, \botY+\frameIn);
  }
  \pgfmathsetmacro\zh{(\trimH-2*\frameOut)/8}%
  \foreach \l [count=\i] in {A,B,C,D,E,F,G,H} {
    \pgfmathsetmacro\zy{\topY-\frameOut-(\i-0.5)*\zh}
    \node[coverrule, font=\coverzone\fontsize{6}{7}\selectfont] at (\fx+\zb, \zy) {\l};
    \node[coverrule, font=\coverzone\fontsize{6}{7}\selectfont] at (\fx+\trimW-\zb, \zy) {\l};
  }
  \foreach \i in {1,...,7} {
    \pgfmathsetmacro\zy{\topY-\frameOut-\i*\zh}
    \draw[coverrule, line width=0.45pt] (\fx+\frameOut, \zy) -- (\fx+\frameIn, \zy);
    \draw[coverrule, line width=0.45pt] (\fx+\trimW-\frameOut, \zy) -- (\fx+\trimW-\frameIn, \zy);
  }
}

% A numbered balloon, as the site's pictures have.
\newcommand\balloon[1]{%
  \tikz[baseline=(b.base)]\node[circle, draw=covermark, line width=0.9pt, inner sep=0pt,
    minimum size=0.17in, text=covermark, font=\coverlabel\fontsize{7}{7}\selectfont] (b) {#1};}

% A cell of a title block: its label small and yellow, its value under it.
\newcommand\blockcell[2]{%
  {\coverlabel\fontsize{6}{7}\selectfont\color{covermark}\MakeUppercase{#1}}\\[1.5pt]
  {\fontsize{8.6}{10}\selectfont\color{coverink}#2}}

\begin{document}
\AddToShipoutPictureBG*{\put(0,0){%
\begin{tikzpicture}[x=1in, y=1in]
  \useasboundingbox (0,0) rectangle (\coverW, \coverH);
  \fill[coverpaper] (0,0) rectangle (\coverW, \coverH);

  % The drafting grid, from the front's corner, across all three sides.
  \begin{scope}
    \clip (0,0) rectangle (\coverW, \coverH);
    \pgfmathsetmacro\gridmm{1/25.4}
    \foreach \k in {-90,...,90} {
      \pgfmathsetmacro\gx{\frontX + \k*5*\gridmm}
      \pgfmathtruncatemacro\major{mod(abs(\k),5)==0 ? 1 : 0}
      \ifnum\major=1 \def\gc{covergridmajor}\def\gw{0.6pt}\else \def\gc{covergridminor}\def\gw{0.35pt}\fi
      \ifdim\gx pt>-0.1pt \ifdim\gx pt<\coverW pt
        \draw[\gc, line width=\gw] (\gx, 0) -- (\gx, \coverH);
      \fi\fi
    }
    \foreach \k in {-60,...,60} {
      \pgfmathsetmacro\gy{\botY + \k*5*\gridmm}
      \pgfmathtruncatemacro\major{mod(abs(\k),5)==0 ? 1 : 0}
      \ifnum\major=1 \def\gc{covergridmajor}\def\gw{0.6pt}\else \def\gc{covergridminor}\def\gw{0.35pt}\fi
      \ifdim\gy pt>-0.1pt \ifdim\gy pt<\coverH pt
        \draw[\gc, line width=\gw] (0, \gy) -- (\coverW, \gy);
      \fi\fi
    }
  \end{scope}

  % ============================================================ the front
  \sheetframe{\frontX}{6}
  \pgfmathsetmacro\fl{\frontX + \inset}
  \pgfmathsetmacro\fr{\frontX + \trimW - \inset + 0.05}

  \node[anchor=north west, inner sep=0pt, text=covermark,
    font=\coverlabel\fontsize{9}{11}\selectfont] (kicker) at (\fl, \topY - \inset) {\MakeUppercase{ @@kicker@@ }};
  \node[anchor=north west, inner sep=0pt, text=coverink, align=left,
    font=\coverdisplay\fontsize{52}{54}\selectfont] (title) at ([xshift=-0.03in, yshift=-0.16in]kicker.south west)
    { @@title-lines@@ };
  \fill[covermark] ([xshift=0.03in, yshift=-0.2in]title.south west) rectangle ++(1.15, 0.05);
  \node[anchor=north west, inner sep=0pt, text=coverdim,
    font=\coverlight\fontsize{16}{19}\selectfont] (tagline) at ([xshift=0.03in, yshift=-0.42in]title.south west)
    { @@tagline@@ };

  % The book's cover art (its book.json "cover" says what it shows).
  \node[anchor=south east, inner sep=0pt] (art) at (\fr, \botY + 0.88)
    {\includegraphics[width=3.75in, height=5.3in, keepaspectratio]{@@art@@}};

  % Down the left: the notes, the key to the colours, and the title block.
  \pgfmathsetmacro\colW{1.72}
  \node[anchor=north west, inner sep=0pt, text=covermark,
    font=\coverlabel\fontsize{6.4}{8}\selectfont] (notes) at (\fl, \botY + 6.12) {NOTES};
  \node[anchor=north west, inner sep=0pt, text width=\colW in, text=coverink,
    font=\fontsize{8.3}{11.2}\selectfont] (notelist) at ([yshift=-0.14in]notes.south west)
    {\raggedright\parskip=7pt\relax @@notes@@ };

  \pgfmathsetmacro\rowH{0.36}
  \foreach \r in {0,1,2} {
    \draw[coverrule, line width=0.45pt] (\fl, \botY + 0.88 + \r*\rowH) rectangle ++(\colW, \rowH);
  }
  \draw[coverrule, line width=1.1pt] (\fl, \botY + 0.88) rectangle ++(\colW, 3*\rowH);
  \node[anchor=north west, align=left, inner sep=0pt] at (\fl + 0.08, \botY + 0.88 + 3*\rowH - 0.06) {\blockcell{By}{ @@author@@ }};
  \node[anchor=north west, align=left, inner sep=0pt] at (\fl + 0.08, \botY + 0.88 + 2*\rowH - 0.06) {\blockcell{Edition}{ @@edition@@ }};
  \node[anchor=north west, align=left, inner sep=0pt] at (\fl + 0.08, \botY + 0.88 + \rowH - 0.06) {\blockcell{Describes}{ @@describes@@ }};

  % ============================================================ the spine
  % The frames' outer lines run on across it, so that the three sides read
  % as one sheet; the lettering only once there are pages enough to carry it.
  \draw[coverrule, line width=0.45pt] (\spineX - 0.01, \topY - \frameOut) -- (\frontX + 0.01, \topY - \frameOut);
  \draw[coverrule, line width=0.45pt] (\spineX - 0.01, \botY + \frameOut) -- (\frontX + 0.01, \botY + \frameOut);
  \ifnum @@spine-text@@=1
    \pgfmathsetmacro\sx{\spineX + \spine/2}
    \pgfmathsetmacro\sfs{min(15, 0.4*\spine*72.27)}
    \pgfmathsetmacro\sfa{0.6*\sfs}
    \node[rotate=-90, anchor=west, inner sep=0pt, text=coverink,
      font=\coverdisplay\fontsize{\sfs}{\sfs}\selectfont] (stitle) at (\sx, \topY - 0.62) {@@title@@};
    \node[rotate=-90, anchor=west, inner sep=0pt, text=covermark,
      font=\coverlabel\fontsize{\sfa}{\sfa}\selectfont] at ([yshift=-0.24in]stitle.east) {\MakeUppercase{@@author@@}};
    \node[rotate=-90, anchor=east, inner sep=0pt, text=coverdim,
      font=\covermono\fontsize{\sfa}{\sfa}\selectfont] at (\sx, \botY + 0.62) {@@version@@};
  \fi

  % ============================================================ the back
  \sheetframe{\backX}{6}
  \pgfmathsetmacro\bl{\backX + \inset}
  \pgfmathsetmacro\bw{\trimW - 2*\inset}
  \node[anchor=north west, inner sep=0pt, text=covermark,
    font=\coverlabel\fontsize{8}{10}\selectfont] (category) at (\bl, \topY - \inset) {\MakeUppercase{ @@category@@ }};
  \node[anchor=north west, inner sep=0pt, text width=\bw in, text=coverink,
    font=\coverdisplay\fontsize{22}{25}\selectfont] (headline) at ([yshift=-0.16in]category.south west)
    {\raggedright @@headline@@ };
  \node[anchor=north west, inner sep=0pt, text width=\bw in, text=coverink,
    font=\fontsize{9.4}{13.2}\selectfont] (blurb) at ([yshift=-0.2in]headline.south west)
    {\raggedright\parskip=6pt\relax @@blurb@@ };

  % Raised and kept to 2.5 in tall, so that it and its caption clear the barcode.
  \node[anchor=south west, inner sep=0pt] (detail) at (\bl, \botY + 2.55)
    {\includegraphics[width=\bw in, height=2.5in, keepaspectratio]{@@detail@@}};
  \node[anchor=north west, inner sep=0pt, text width=3.15in, text=coverdim,
    font=\fontsize{6.8}{8.5}\selectfont] at ([yshift=-0.07in]detail.south west)
    {@@detail-caption@@};

  % Who published it, what it may be shared under, and where its source is.
  \node[anchor=south west, inner sep=0pt, text width=3.15in, text=coverdim,
    font=\fontsize{7.2}{9.4}\selectfont] at (\bl, \botY + 0.9)
    {\raggedright @@imprint@@\\ @@licence-line@@\\ {\covermono\fontsize{6.8}{9.4}\selectfont @@source@@ }};

  % The ISBN's barcode, where KDP puts its own: black on
  % white, 2.5 x 1.7 in with its 0.25 in of white padding, at the bottom
  % right of the back and no closer than 0.25 in to any edge -- here 0.1 in
  % inside the sheet's frame. tools/book/build.mjs draws it from book.json's
  % isbn.print (KDP's); with no ISBN yet the box is left
  % white.
  \pgfmathsetmacro\bcx{\backX + \trimW - \frameIn - 0.1 - 2.5}
  \pgfmathsetmacro\bcy{\botY + \frameIn + 0.1}
  \fill[white] (\bcx, \bcy) rectangle ++(2.5, 1.7);
@@barcode@@
\end{tikzpicture}}}
\null
\end{document}
"""
