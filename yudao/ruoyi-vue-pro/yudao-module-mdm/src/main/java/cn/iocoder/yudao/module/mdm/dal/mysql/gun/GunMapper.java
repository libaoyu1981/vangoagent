package cn.iocoder.yudao.module.mdm.dal.mysql.gun;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.gun.GunDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface GunMapper extends BaseMapperX<GunDO> {

    default PageResult<GunDO> selectPage(GunPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<GunDO>()
                .likeIfPresent(GunDO::getGunCode, reqVO.getGunCode())
                .eqIfPresent(GunDO::getStationCode, reqVO.getStationCode())
                .eqIfPresent(GunDO::getOilCode, reqVO.getOilCode())
                .eqIfPresent(GunDO::getStatus, reqVO.getStatus())
                .orderByDesc(GunDO::getId));
    }

    default GunDO selectByGunCode(String gunCode) {
        return selectOne(GunDO::getGunCode, gunCode);
    }

}
