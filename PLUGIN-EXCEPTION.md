# campi Plugin Exception, version 1.0

campi is licensed under the GNU General Public License, version 3 or (at your option) any later version ([LICENSE](https://github.com/mohas95/campi_server/blob/main/LICENSE)), with the following additional permission.

**In short:** campi itself, and any modified version of it, stays under the GPL. Plugins and pipelines that work with campi only through its plugin and pipeline interfaces may use **any licence you like**, open or closed, free or commercial.

---

## Additional permission under GNU GPL version 3 section 7

Copyright (C) Mohamed Debbagh and the campi contributors.

### Definitions

- **"campi"** means the software in this repository and any version of it distributed under this licence.

- **"Extension Interfaces"** means:
  - the plugin API: the module `campi_plugin` (`campi_plugin.py`), the objects it defines, and the objects campi passes to a plugin through it (such as the plugin context, frames and captures);
  - the pipeline API: the module `camera.pipeline_definition` (`camera/pipeline_definition.py`) and the objects it defines;
  - the documented conventions for extensions: the `PLUGIN` and pipeline definitions campi looks for, the `campi.plugins` entry point group, a plugin's `panel.js` and the browser functions campi's web page offers to it (`window.campi`), and campi's HTTP endpoints.

- **"Extension"** means a work, such as a plugin or a pipeline, that is loaded and run by campi through the Extension Interfaces, and that uses or refers to campi only through the Extension Interfaces. A work that contains, or is based on, any other part of campi's code is not an Extension.

### Permission

As a special exception, the copyright holders of campi give you permission to write an Extension, to combine it with campi so that campi loads and runs it (including in the same process), and to copy, modify, distribute and convey that Extension under terms of your choice, without the Extension or its distribution becoming subject to the terms of the GNU GPL. This applies whether the Extension is distributed on its own, as a package (for example on PyPI), or alongside campi.

### Limits

1. This permission covers Extensions only. campi itself, including the Extension Interfaces and any changes you make to them or to any other part of campi, remains under the GNU GPL. If you distribute campi together with an Extension, campi's part must still be offered under the GNU GPL, with its source.
2. The plugins and pipelines that ship with campi (in `plugins/` and `camera/pipelines/`) are part of campi and are licensed under the GNU GPL with this exception, like the rest of campi. If you copy their code into your own work, that work is based on campi and isn't an Extension.
3. The **examples** in the documentation (`docs/`) that are meant to be copied, such as the example plugin and pipelines, are additionally licensed under the [MIT No Attribution License (MIT-0)](https://spdx.org/licenses/MIT-0.html), so you can use them as the starting point of an Extension under any licence, without keeping a copyright notice.

### Modified versions

If you modify campi, you may extend this exception to your version, but you are not obliged to. If you do not wish to, delete this exception from your version.

---

*This exception follows the model of well-known GPL exceptions (such as the GCC Runtime Library Exception and the GPL linking exceptions). It is not legal advice; if you depend on it for something important, have it reviewed.*
