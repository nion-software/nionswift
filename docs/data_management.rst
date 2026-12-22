:orphan:

.. _data-management:

Data Management
===============

.. _Import Export:

Import/Exporting
----------------
When you import files, they are copied into your project as items and stored in an internal format.

You can also export items to files. The exported files can be used in other programs. Exporting a file does not remove it from your project.

.. _Import:

Importing
+++++++++
You can import data from several data formats.

You can drag files directly into the data panel to import.

You can drag files directly into an empty display panel to import.

You can import files using the :menuselection:`File --> Import...` menu item. This will allow you to select which files to import. The files will appear in your project.

You can import a folder of files using :menuselection:`File --> Import Folder...` menu item. This will import all files that are importable within the folder. The files will appear in your project.

.. _Export:

Exporting Data
++++++++++++++
You can export data to several data formats. When exporting data, you can choose to export a single item or multiple items. Exporting data does not include graphics on the associated display.

The data format to which you are exporting must support data in the format of the data item you are choosing to export. For instance, you cannot export a 2D collection of 1D data to TIFF, which only supports images.

* **JPEG** - JPEG files are lossy compressed files. They are good for a visual representation of the data.
* **PNG** - PNG files are lossless compressed files. They are good for an exact visual representation of the data.
* **GIF** - GIF files are lossless compressed files. They are good for an exact visual representation of the data.
* **BMP** - BMP files are uncompressed files. They are good for an exact visual representation of the data.
* **WebP** - WebP files are compressed files. They are good for a visual representation of the data.
* **CSV Raw** - CSV files are text files. They are good for a human-readable representation of the data in a simple format.
* **CSV 1D** - CSV files are text files. The 1D variant includes calibration information.
* **DigitalMicrograph** - DigitalMicrograph files are used to transfer data to DigitalMicrograph.
* **TIFF (Baseline)** - TIFF Baseline files are lossless compressed files. They are good for an exact visual representation of the data. The data is converted to 8-bit in this format.
* **TIFF (ImageJ)** - TIFF ImageJ files are lossless compressed files that support float 32 data format. They are useful for visual display and for transferring small files between programs.
* **Raw NumPy** - Raw NumPy files include the data in the NumPy file format as well as a sidecar file containing the metadata. The two files zipped together are equivalent to the NData 1 format.
* **NData 1** - NData files include all the data and calibration information and are useful for transferring small data items between programs. The NData 1 format is a zip file.
* **NData HDF** - NData HDF files include data, calibration and other metadata, and display and can be used to transfer display and data between programs. This format is good for large data items.

Export formats which save the metadata of a data item also record where the data came from. The record is in the metadata under ``provenance``, with these entries:

* ``original_project_uuid`` - The UUID of the project which first exported the data. It is the unique identifier stored in the project's ``.nsproj`` file.
* ``original_project_name`` - The name of that project.
* ``original_data_item_uuid`` - The UUID of the data item in that project. The data item may have changed since the export, so a matching UUID doesn't mean that the data is the same.
* ``original_data_item_title`` - The title of that data item.

If you import the file into another project and export it again from there, the record still gives the first project and its data item. After you import a file, the :ref:`Metadata Panel` shows the record. The record doesn't describe how the data was computed.

.. note::
    Files exported by earlier versions of Nion Swift have no record. If you import one of them and export it again, the record gives the project into which you imported it, and the data item in that project.

You can select which data items to export by selecting one or more items in the data panel and context clicking on one of the items and then choosing the :menuselection:`File --> Export Single...` or the :menuselection:`File --> Export Multiple...` menu item.

The :menuselection:`File --> Export Single...` menu item will export the currently focused item to the data format that you choose and with the specific file name and location that you specify.

The :menuselection:`File --> Export Multiple...` menu item will export the selected items to the data format that you choose but with a filename generated from a checklist of properties. All selected items will be exported to the same folder that you choose.

You can also export an item in a display panel by context clicking on the display panel and choosing :menuselection:`Export Single...`. If multiple display panels are selected, you can also choose :menuselection:`File --> Export Multiple...`.

Exporting Data and Display
++++++++++++++++++++++++++

The NData HDF format is a good choice for exporting data and display information. The NData HDF format includes the data, calibration, and other metadata, as well as the display information. The display information includes the display type, the display settings, and the graphics. The NData HDF format is good for transferring data and display information between programs.

Exporting a Display Item to SVG
+++++++++++++++++++++++++++++++

You can also represent a graphic representation of your display using :menuselection:`File --> Export SVG...`. The graphic representation will be saved as an SVG file and will include a visual representation of the data as either an image or a line plot and will also include any graphics.

As a convenience you can specify the size of the SVG file in pixels, inches, or centimeters.

The SVG file is resolution independent and can be opened in a web browser or a vector graphics program for further editing.

.. note::
    You cannot import SVG files into Nion Swift. SVG files are only for exporting graphics and visual representations of data. They do not contain the underlying data or metadata necessary to recreate the display in Nion Swift.

.. _Managing Projects:

Managing Projects
-----------------
Data is organized into projects, which hold the data and a description of the connections between the data.

A project may represent a particular session on an instrument, an ongoing session, or another grouping of data.

Only one project can be open at once and the name of the project is shown in the title bar of the main window.

The project is stored on disk and is typically a combination of an index file and a folder of data stored at the same folder level.

The index file has the suffix '.nsproj' and the data folder is named with the same base name as the index file with 'Data' appended to the name.

It is not possible (currently) to rename projects.

It is not possible (currently) to transfer data items between projects.

Projects from previous versions may be a folder with both the index file, with the suffix of '.nslib', and data folder inside.

You can create a new project using the menu item :menuselection:`File --> New Project...`. You will be asked to choose a location in which to create the project and a name for the project. Two files will be created within the folder you select: an index file with the base name your select for the project and the suffix '.nsproj' and a data folder with the base name you select for the project and the suffix 'Data'.

You can switch projects by using the menu :menuselection:`File --> Recent Projects`.

You can also switch projects by using the menu :menuselection:`File --> Choose Project...`. A list of recent projects will be shown. You can also create a new project or open a previous project from the resulting dialog. You can mouse over the list of projects to see their location. You can right-click on a project to open its location or remove it from the list.

You can open an existing project that does not appear in either the choose project dialog or the recent projects menu. Use :menuselection:`File --> Open Project...`. You will be asked to select a file with the suffix of either '.nsproj' or '.nsindex' (for older projects).

We recommend creating new projects frequently in order to keep the number of items per project limited.

.. _Backup:

Backup
------
You can back up your project by copying the index file and the data folder.

Be sure to exit Nion Swift before backing up the project.

Also take care not to modify multiple copies of the project.

To restore a project, you can copy the index file and data folder to your local machine and then use :menuselection:`File --> Open Project...` to open the restored project.

To copy a project under a new name, name the copied data folder with the base name of the copied index file followed by ' Data', e.g. 'Sample Copy.nsproj' and 'Sample Copy Data'. A file manager names the copies differently, e.g. 'Sample - Copy.nsproj' and 'Sample Data - Copy', and the copy then doesn't find its own data folder. Nion Swift reports the missing data folder when you open the copy, unless the original data folder is still beside the copy. In that case the copy opens the data of the original project, and changes to the data in the copy also change the original project. Removing a data item in the copy also removes it from the original project.

.. _Recovery:

Recovery
--------
If you lose your index file or it becomes corrupt, the data in the project may still be recoverable. Contact us to proceed.

When a project's data folder holds two files of one data item, e.g. after you copy a file in the data folder or a file sync makes a conflict copy, Nion Swift loads one of them and moves the other to the same place in a folder beside the data folder, e.g. 'Sample Data Duplicates'. The log names both files. To use the other file, quit Nion Swift and move it back in place of the one it loaded. Nion Swift doesn't rename or copy this folder with the project, so move or delete it yourself.
