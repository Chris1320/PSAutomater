<div align="center">
    <img src="./.doc/assets/icon.png" width="128" height="128" alt="PSAutomater Icon">
    <h1>PSAutomater</h1>
    <p>A Photoshop Editing Automation Tool for bulk editing.</p>
</div>

- Control your Photoshop installation and turn spreadsheet contents and a Photoshop PSD template into processed files.
- Each row in your spreadsheet fills text layers, swaps images, toggles layer visibility, and exports a new file.
- Build the workflow visually by connecting nodes in a graph
- Check the live preview before exporting the full batch.
- Work on Windows and Linux without Adobe Photoshop using its built-in `PSDTools` engine.

This is the next version of my "xlsx2psd" project. (Its last version is 0.1.10)

![Main interface](./.doc/assets/main-interface.png)

## PSAutomater vs. Photoshop Variables

Adobe Photoshop has a built-in Variables and Data Sets feature that swaps text, pixels, and visibility from a CSV or tab-delimited text file.
If you already have Photoshop, pre-cropped photos, and only need `.psd` outputs, Variables gets the job done without extra software.

| Feature              | Photoshop Variables                   | PSAutomater                                                                            |
| -------------------- | ------------------------------------- | -------------------------------------------------------------------------------------- |
| Spreadsheet input    | `.csv` or tab-delimited `.txt` only   | `.xlsx` workbooks with sheet selection                                                 |
| Photoshop required   | Yes                                   | Optional                                                                               |
| Image pre-processing | None                                  | Face crop, normalize brightness, remove background, and more using Pre-Processor Nodes |
| Text templates       | One column per layer                  | Combine columns and methods (e.g. `{First} {Last.upper()}`)                            |
| Output formats       | `.psd` only (extra step for PNG/JPG)  | `.psd`, `.png`, `.jpg`, `.bmp`, `.webp`, and `.tiff`                                   |
| Output filenames     | Fixed presets (data set name, serial) | Custom templates (e.g. `{ID}_{Full Name}`)                                             |
| Preview and reuse    | Saved inside each `.psd`              | Live per-node preview, single-row test, reusable `.psapipeline`                        |

## Installation

### Windows (prebuilt ZIP)

1. Download the latest Windows `.zip` file from the
   [GitHub Releases](https://github.com/Chris1320/PSAutomater/releases) page.
2. Extract the archive to a folder on your computer.
3. Run `psautomater.exe`.

> [!NOTE]
> No Python installation is required for the prebuilt Windows package.

### Running from source (Windows & Linux)

Running from source requires Python 3.14 or newer and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Chris1320/PSAutomater.git
cd PSAutomater
git lfs pull
uv sync
uv run python -m psautomater
```

Pass `--debug` to write verbose logs to `data/logs/`.

> [!CAUTION]
>
> MacOS is not officially supported. PSAutomater is tested only on Windows and Linux.

## Basic usage

When PSAutomater opens, you are greeted with the main interface and the starter nodes.

![Main interface](./.doc/assets/main-interface.png)

1. **Choose a spreadsheet.** Double-click the **Spreadsheet** node, or select it and click **Configure Parameters...**
   in the left sidebar. Pick your `.xlsx` file and select the sheet that holds your data.
2. **Choose a PSD template.** Double-click **PSD Template**, or select it and click **Configure Parameters...** in the
   left sidebar, and select your `.psd` file.
3. **Map spreadsheet columns to layers.** Double-click **Layer Mapper** to see the layers in your PSD. Enter
   placeholders like `{Full Name}` for text layers or enable an image wire for a layer if you want to pass
   photos through pre-processor nodes first. Pick how replacement images fit the original layer bounds.
4. **Configure the export.** Double-click **Save File**. Choose an output folder, select a format, and set
   a filename template such as `{ID}_{Full Name}` or `output_{row_number}`.
5. **Check the live preview.** Click any node on the canvas to see its output in the **Live Preview** dock on the
   right. Change **Preview Row** in the left inspector to inspect other rows.
   Previews run in memory without writing files or opening Photoshop.
6. **Test one row, then run the batch.** Click **Process One** in the toolbar to export just the current preview row.
   Once that file looks right, click **Start Generation** to process every row. Click the same button again to stop a
   running batch.
7. **Inspect errors and save your pipeline.** If a row fails, select the highlighted node and click
   **View Node Failures** in the inspector to see which row failed and why. Use **File > Save Pipeline** to save your
   graph as a `.psapipeline` file for later reuse.

### Working with the graph

![Left sidebar](./.doc/assets/left-sidebar.png)

- **Add nodes.** Double-click a node in the **Node Palette** on the left, or select it and click **Add Selected Node**.
  Drag from an output port to a matching input port to connect nodes.
- **Disable or delete nodes.** Uncheck **Enabled** in the inspector to bypass a node without removing it. To delete a
  node, select it and press `Delete` or `Backspace`, right-click it and choose **Delete Node**, or click **Delete Node**
  in the inspector. The last remaining copy of each starter node cannot be deleted.
- **Error policy.** In the toolbar, choose **Skip failed row and continue** to finish the rest of the batch after a row
  error, or **Abort batch on first error** to stop right away.

### Template placeholders

![Template placeholders](./.doc/assets/templating.png)

Any text field that accepts templates can read columns from your spreadsheet:

- Use `{Column Name}` to insert a cell value, including column names with spaces.
- Use `{row_number}` for the 1-based row number (`1`, `2`, `3`, ...) or `{row_index}` for the 0-based index (`0`, `1`,
  `2`, ...).
- Basic Python string methods work inside braces, such as `{Name.upper()}` or `{Name.strip()}`.
- Use `{{` and `}}` when you need literal curly braces in the output text.

## Engines

Pick the backend in the toolbar's **Engine** dropdown:

- **COM (Windows only, Recommended)**. Connects directly to your local copy of Adobe Photoshop. Use it when your template relies on
  Photoshop-specific text rendering, layer styles, or Smart Objects that `PSDTools` cannot reproduce identically.
- **PSDTools.** Works on Windows and Linux without Adobe Photoshop installed. It edits text layers in place so
  they stay editable when saved as `.psd`, and Live Preview always uses it.

## Nodes

Pipelines flow through four stages: Inputs, Pre-processors, Processors, and Output.

1. **[Inputs](#input-nodes)**: These nodes bring spreadsheet rows and PSD templates into the graph.
2. **[Pre-processors](#pre-processor-nodes)**: These nodes prepare text values or images before PSD editing.
3. **[Processors](#processor-nodes)**: These nodes edit layers inside an open PSD session.
4. **[Output](#output-nodes)**: These nodes export the modified document to disk.

### Input nodes

#### Spreadsheet

Loads rows from an `.xlsx` workbook and lets you choose the target sheet.

- **Spreadsheet (`.xlsx`)**: The path of the workbook file to load.
- **Target Sheet**: The name of the sheet to read from the workbook.
- **Preview Row (0-based)**: The row number to preview in the **Live Preview** dock. This does not affect the batch run.

![Spreadsheet node configuration](./.doc/assets/nodes-input-spreadsheet.png)

#### PSD Template

Opens the `.psd` template document and passes it to downstream processor nodes.

- **PSD Template File**: The path of the `.psd` file to load.

![PSD Template node configuration](./.doc/assets/nodes-input-psd_template.png)

### Pre-processor nodes

#### Load Image from Column

Loads an image referenced by a spreadsheet column or path template, applies EXIF orientation fixes, and outputs an
`Image` wire. Relative paths resolve from the spreadsheet's folder first, then the saved pipeline's folder.

- **Image Column / Path Template**: Spreadsheet column or path template like `{photo}` that resolves to an image file.

![Load Image from Column node configuration](./.doc/assets/nodes-pre_processor-load_image_from_column.png)

#### Face Crop

Detects faces and crops portraits into a centered `1:1` square, falling back to a center crop when no face is found.

- **Target Square Size (px)**: Width and height of the output square image (default `2048`).
- **Face Padding Ratio**: Fraction of the detected face height added as margin on all sides (default `0.6`).
- **Detection Score Threshold**: Minimum confidence score from `0.1` to `0.99` to accept a detected face (default
  `0.6`).
- **Max Inference Dimension (px)**: Downscales large images during face detection so high-resolution photos detect
  reliably (default `1024`).
- **Log Missing Faces to File**: Writes filenames with no detected face to a log file during batch runs.
- **Missing Faces Log Path**: File path for the missing-face log (default `no_face_detected.txt`).

![Face Crop node configuration](./.doc/assets/nodes-pre_processor-face_crop.png)

#### Brightness & Contrast Normalize

Evens out lighting across photos using an optional soft contrast stretch and gamma brightness adjustment.

- **Target Brightness (%)**: Target average midtone brightness from `1` to `99` (default `55`).
- **Enable Soft Contrast Stretch**: Stretches image dynamic range between the 1st and 99th percentiles before applying
  gamma adjustment.
- **Black Point (0-255)**: Target shadow level when soft contrast stretch is enabled (default `25.0`).
- **White Point (0-255)**: Target highlight level when soft contrast stretch is enabled (default `230.0`).

![Brightness & Contrast Normalize node configuration](./.doc/assets/nodes-pre_processor-brightness_and_contrast_normalize.png)

#### Remove Background

Cuts out foreground subjects using local `rembg` ONNX models.

> [!NOTE]
>
> `rembg` downloads the selected model weights the first time you use it.

- **Segmentation Model**: Model to run (`u2net_human_seg`, `u2netp`, `silueta`, `birefnet-general-lite`,
  `birefnet-general-fp16`, `bria-rmbg`, `isnet-general-use`, `u2net`, or `birefnet-portrait`). `u2netp` and `silueta`
  are fastest on CPU, while `birefnet-*` and `bria-rmbg` produce sharper edges.
- **ONNX Execution Provider**: Choose `auto` (uses CUDA, DirectML, or CoreML GPU if installed, then falls back to CPU),
  `gpu`, or `cpu`.
- **Keep Model Loaded in Memory**: Reuses the loaded ONNX session across previews, **Process One**, and batch runs.
- **Max Inference Dimension (px, 0 = Full)**: Downscales large images to compute the alpha mask faster, then applies it
  to the full-resolution image (default `1024`; `0` disables downscaling).
- **CPU Inference Threads (0 = Auto)**: Limits ONNX Runtime CPU threads (`0` lets ONNX Runtime choose automatically).
- **Smooth Mask Edges**: Applies extra post-processing to soften rough cutout edges.

![Remove Background node configuration](./.doc/assets/nodes-pre_processor-remove_background.png)

#### Photoshop: Remove Background

Cuts out foreground subjects using Adobe Photoshop's native Remove Background via `COM` (Windows only). It works with
both `COM` and `PSDTools` pipelines on Windows and has no configurable parameters.

During **Live Preview**, this node passes the image through unchanged without launching Photoshop. Use **Process One**
to test the cutout with Photoshop.

![Photoshop: Remove Background node configuration](./.doc/assets/nodes-pre_processor-photoshop_remove_background.png)

#### Resize Image

Resizes an image to a target width and height using [Lanczos resampling](https://en.wikipedia.org/wiki/Lanczos_resampling).

- **Target Width (px)**: Output image width (default `1024`).
- **Target Height (px)**: Output image height (default `1024`).
- **Aspect Ratio Mode**: Choose `fit` (centered on a transparent canvas), `fill` (cropped to fill), or `stretch`.

![Resize Image node configuration](./.doc/assets/nodes-pre_processor-resize_image.png)

#### Format Row Values

Cleans text columns in incoming spreadsheet rows and computes new derived columns from template expressions.

- **Trim Leading & Trailing Whitespace**: Removes extra spaces from the start and end of text values.
- **Text Case Normalization**: Changes letter case using `none`, `upper`, `lower`, or `title`.
- **Target Columns**: Comma-separated column names to format. Leave blank to format all text columns.
- **Computed / Overridden Columns**: Key-value pairs that create or replace columns using `{column}` templates.

![Format Row Values node configuration](./.doc/assets/nodes-pre_processor-format_row_values.png)

### Processor nodes

#### Layer Mapper

Edits multiple text and image layers in one node using `{column}` templates and optional wired `Image` inputs.

- **Preserve Original Layer Bounds**: Keeps replacement images aligned to each layer's original position and size.
- **Binding Mode**: Per-layer option to leave a layer unchanged, bind it to a `{column}` text or filepath template, or
  expose an `Image` input port on the node for pre-processed images.
- **Fit Mode**: Per-layer image fitting mode: `Best Fit (Keep Aspect Ratio)`, `Stretch to Layer Dimensions`, or
  `Original Size (Do Not Resize)`.
- **Template Editor / Insert Column**: Text area for `{column_name}` templates with `{` autocomplete and an
  **Insert {col}** helper button.

![Layer Mapper node configuration](./.doc/assets/nodes-processor-layer_mapper.png)

#### Replace Text Layer

Replaces the text on a single text layer using a `{column}` template.

- **Target Text Layer Name**: Exact name of the text layer in the PSD to update.
- **Replacement Text Template**: Multiline replacement text supporting `{column_name}` placeholders from a connected
  `Row` wire.

![Replace Text Layer node configuration](./.doc/assets/nodes-processor-replace_text_layer.png)

#### Replace Image Layer

Replaces a single pixel layer or Smart Object from a connected `Image` wire or a fallback filepath template.

- **Target Image Layer Name**: Exact name of the pixel layer or Smart Object in the PSD to replace.
- **Fallback Image Path Template**: Filepath template like `{photo}` used when no `Image` wire is connected.
- **Preserve Original Layer Bounds**: Keeps the replacement image aligned to the layer's original bounds.
- **Image Fit Mode**: Controls how the replacement fits the layer bounds: `fit`, `stretch`, or `none`.

![Replace Image Layer node configuration](./.doc/assets/nodes-processor-replace_image_layer.png)

#### Layer Visibility & Opacity

Shows, hides, or changes the opacity of a single layer in the PSD document.

- **Target Layer Name**: Exact name of the layer to update.
- **Visibility**: Accepts `true`/`false` or a `{column}` template. Values of `false`, `0`, `no`, `off`, `hidden`, or
  blank hide the layer; any other value shows it.
- **Opacity (%)**: Layer opacity from `0.0` to `100.0` (default `100.0`).

![Layer Visibility & Opacity node configuration](./.doc/assets/nodes-processor-layer_visibility_and_opacity.png)

### Output nodes

#### Save File

Exports the edited PSD document to `.psd` or a raster image format.

- **Output Directory**: Folder where exported files are written.
- **Filename Template**: Output filename template (with or without extension) supporting `{column_name}` and
  `{row_number}` placeholders (default `output_{row_number}`).
- **Output Format**: Export file format: `psd`, `png`, `jpg`, `bmp`, `webp`, or `tiff`.
- **Print DPI (Raster Exports)**: DPI metadata from `72` to `1200` for raster exports (default `300`).
- **JPEG / WebP Quality (1-100)**: Compression quality for `.jpg` and `.webp` exports (default `95`).

![Save File node configuration](./.doc/assets/nodes-output-save_file.png)

## Definition of terms

- **Pipeline.** A graph of connected nodes that runs in order to produce your output files.
- **Batch.** One full run of the pipeline across every row in the spreadsheet.
- **Generation.** One completed pass of the pipeline for a single row.
- **Processing.** Running an individual node.
- **Row.** One spreadsheet entry that drives a single generation through the graph.
- **Preview.** In-memory evaluation of the selected node and its upstream nodes for one row.
- **Inputs.** Nodes that bring spreadsheet rows or `.psd` templates into the graph, such as **Spreadsheet** and
  **PSD Template**.
- **Pre-processors.** Nodes that prepare text values or images before PSD editing, such as **Load Image from Column**,
  **Face Crop**, and **Remove Background**.
- **Processors.** Nodes that edit layers inside an open PSD session, such as **Layer Mapper**, **Replace Text Layer**,
  and **Replace Image Layer**.
- **Output.** Nodes that export the modified document to disk via **Save File**.
- **Port / Wire.** Node sockets and connections that carry row data, images, and PSD sessions between nodes.
- **Engine.** The PSD backend chosen for the pipeline, either `PSDTools` or Windows `COM`.
- **Session.** An open PSD document passed through processor and output nodes while a row runs.
- **Error policy.** What a batch does when a node fails on a row: skip the row or stop the batch.

## License

PSAutomater is licensed under the [MIT License](LICENSE).

Resources used:

- [Adobe photoshop icons created by Fathema Khanom - Flaticon](https://www.flaticon.com/free-icons/adobe-photoshop)
- [Spreadsheet icons created by Creatype - Flaticon](https://www.flaticon.com/free-icons/spreadsheet)
- [Psd icons created by Good Ware - Flaticon](https://www.flaticon.com/free-icons/psd)
- [Xlsx icons created by Creativenoys01 - Flaticon](https://www.flaticon.com/free-icons/xlsx)
- [Video play icons created by Erifqi Zetiawan - Flaticon](https://www.flaticon.com/free-icons/video-play)
