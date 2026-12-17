## Basic setup

-   Actually supported version is up to v21
-   from Resolve 21.1, Python scripting needs **DaVinci Resolve Studio**; the free edition dropped it
-   install Python 3.6.2 (latest tested v17) or up to 3.9.13 (latest tested on v21)
-   pip install PySide6:
    -   Python 3.9.*: open terminal and go to python.exe directory, then `python -m pip install PySide6`
-   pip install OpenTimelineIO:
    -   Python 3.9.*: open terminal and go to python.exe directory, then  `python -m pip install OpenTimelineIO`
    -   Python 3.6: open terminal and go to python.exe directory, then `python -m pip install git+https://github.com/PixarAnimationStudios/OpenTimelineIO.git@5aa24fbe89d615448876948fe4b4900455c9a3e8` and move built files from `./Lib/site-packages/opentimelineio/cxx-libs/bin and lib` to `./Lib/site-packages/opentimelineio/`. I was building it on Win10 machine with Visual Studio Community 2019 and
    ![image](https://user-images.githubusercontent.com/40640033/102792588-ffcb1c80-43a8-11eb-9c6b-bf2114ed578e.png) with installed CMake in PATH.
-   make sure Resolve Fusion (Fusion Tab/menu/Fusion/Fusion Settings) is set to Python 3.6
    ![image](https://user-images.githubusercontent.com/40640033/102631545-280b0f00-414e-11eb-89fc-98ac268d209d.png)
-   Open AYON **Tray/Admin/Studio settings** > `applications/resolve/environment` and set `RESOLVE_PYTHON3_HOME` for each platform to the Python 3 **install folder**, not its `bin` folder:
    -   Windows: the folder that holds `python.exe`, e.g. `C:/Program Files/Python39`
    -   macOS: the folder that holds `bin` and `lib`, e.g. `/Library/Frameworks/Python.framework/Versions/3.9`
    -   Linux: the folder that holds `bin` and `lib`, e.g. `/opt/python/3.9`
    -   the launch checks the folder: on Windows `python.exe` with `Lib/os.py` (or `python3*.zip` of the embeddable package), on macOS and Linux `bin/python3` with its standard library in `lib`. A shared prefix like `/opt/homebrew` or a venv is not an install folder. Without them, Resolve 21+ silently uses its own bundled Python, which cannot load AYON, so the launch stops with an error instead. A folder inside the install, like `bin` or `Scripts`, is changed to its parent folder, with a warning in the launch log.

## Editorial setup

This is how it looks on my testing project timeline
![image](https://user-images.githubusercontent.com/40640033/102637638-96ec6600-4156-11eb-9656-6e8e3ce4baf8.png)
Notice I had renamed tracks to `main` (holding metadata markers) and `review` used for generating review data with ffmpeg conversion to jpg sequence.

1.  you need to start AYON menu from Resolve/EditTab/Menu/Workspace/Scripts/Comp/**__AYON_Menu__**
2.  then select any clips in `main` track and change their color to `Chocolate`
3.  in AYON Menu select `Create`
4.  in Creator select `Create Publishable Clip` (temporary name)
5.  set `Rename clips` to True, Master Track to `main` and Use review track to `review` as in picture
    ![image](./doc_examples.jpg)
6.  after you hit `ok` all clips are colored to `pink` and marked with AYON metadata tag
7.  on the right-menu column you'll see that all products have been collected correctly
8.  hit `Publish` to trigger the publishing process
