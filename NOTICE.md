# Third-party attribution

The myAudi Auth0/PKCE protocol in `audi_connect/auth0.py` adapts the solution by
GitHub contributor **majd**, published in
[audiconnect/audi_connect_ha PR #905](https://github.com/audiconnect/audi_connect_ha/pull/905),
commit `b4f90ac3e34cdc76dc522eb58a4364578c550aad` (MIT license).
The local callback receiver and standalone session integration are specific to this project.

Warning-light payload semantics (including the empty report when a lamp clears)
are based on **nielsstoltze**'s
[Audi Connect PR #929](https://github.com/audiconnect/audi_connect_ha/pull/929)
(MIT license). The standalone API parser and shared REST sensor use that evidence
without adding provider requests.

MIT License

Copyright (c) 2019 Arjen van Rhijn @arjenvrh

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
