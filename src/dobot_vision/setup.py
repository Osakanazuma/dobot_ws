from setuptools import setup

package_name = 'dobot_vision'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='iwatakazuma',
    maintainer_email='corepiyo.8192@gmail.com',
    description='Camera-based object detection (ArUco) for Dobot Magician',
    license='MIT',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'aruco_detector = dobot_vision.aruco_detector:main',
            'make_marker = dobot_vision.make_marker:main',
            'calibrate = dobot_vision.calibrate:main',
            'goto_marker = dobot_vision.goto_marker:main',
            'pick_marker = dobot_vision.pick_marker:main',
            'pick_and_place = dobot_vision.pick_and_place:main',
        ],
    },
)
