<div align="center">
    <img src="./.doc/assets/icon.png" width="128" height="128" alt="PSAutomater Icon">
    <h1>PSAutomater</h1>
    <p>A Photoshop Editing Automation Tool for bulk editing.</p>
</div>

## About

This is the next version of my "xlsx2psd" project. (Its last version is 0.1.10)

### Definition of Terms

- **Pipeline**: A series of actions that are executed in order to achieve a specific result.
- **Batch**: One full execution run of the pipeline of all input rows.
- **Generation**: One completed pass of the pipeline for a single row.
- **Processing**: Executing an individual node.
- **Row**: One spreadsheet entry that drives a single generation through the graph.
- **Preview**: In-memory evaluation of only the selected node's upstream subgraph for a single row.
- **Inputs**: Nodes that bring rows or `.psd` templates into the graph, such as Spreadsheet and PSD Template nodes.
- **Pre-processors**: Engine-independent nodes that prepare row strings or images before PSD editing, such as "Load Image from Column", "Face Crop", etc.
- **Processors**: Engine-locked nodes that mutate layers inside an open PSD session, such as Layer Mapper, Replace Text, Replace Image, etc.
- **Output**: Engine-locked nodes that save the modified document to `.psd`, `.png`, etc. via "Save File".
- **Port/Wire**: Node connections that carry row data and PSD sessions between nodes.
- **Engine**: The PSD backend bound to the pipeline, either PSDTools or Windows COM.
- **Session**: An open PSD document wrapper, passed along across processor and output nodes for a row.
- **Error Policy**: Batch behavior when a node fails on a row.

## License

Resources used:

- [Adobe photoshop icons created by Fathema Khanom - Flaticon](https://www.flaticon.com/free-icons/adobe-photoshop)
- [Spreadsheet icons created by Creatype - Flaticon](https://www.flaticon.com/free-icons/spreadsheet)
- [Psd icons created by Good Ware - Flaticon](https://www.flaticon.com/free-icons/psd)
- [Xlsx icons created by Creativenoys01 - Flaticon](https://www.flaticon.com/free-icons/xlsx)
- [Video play icons created by Erifqi Zetiawan - Flaticon](https://www.flaticon.com/free-icons/video-play)
